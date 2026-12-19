import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from modules.articles.external_dto import ZendeskArticle
from modules.articles.normalizer import normalize
from modules.articles.service import collect, FEED
from modules.knowledge.internal_dto import split
from modules.knowledge.service import OpenAIStore
from modules.sync.service import Counts, inventory, sync

SOURCE = ZendeskArticle(1, "YouTube", "https://example.org/a",
    '<nav>Spam</nav><h2>Video</h2><a href="../help">Help</a><pre><code>x = 2</code></pre>')


def response(data):
    result = Mock()
    result.json.return_value = data
    return result


class MemoryStore:
    def __init__(self):
        self.rows = []
        self.serial = 0

    def files(self):
        return self.rows

    def upload(self, chunk):
        self.serial += 1
        self.rows.append(dict(id=str(self.serial), status="completed", attributes=chunk.attributes))

    def remove(self, file_id):
        self.rows = [r for r in self.rows if r["id"] != file_id]


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.article = normalize(SOURCE)
        self.store = MemoryStore()

    def execute(self, articles):
        counts = Counts()
        sync(articles, self.store, inventory(self.store), counts)
        return counts

    def test_markdown(self):
        text = self.article.markdown
        for value in ["## Video", "[Help](../help)", "```\nx = 2", "Article URL: https://example.org/a"]:
            self.assertIn(value, text)
        self.assertNotIn("Spam", text)

    def test_pagination_deduplicates(self):
        http = Mock()
        row = vars(SOURCE)
        http.get.side_effect = [response({"results": [row]}),
                                response({"articles": [row], "links": {"next": FEED + "&page=2"}}),
                                response({"articles": [dict(row, id=2)]})]
        self.assertEqual([a.id for a in collect(http, 2)], [1, 2])

    def test_insufficient_data(self):
        http = Mock()
        http.get.side_effect = [response({"results": []}), response({"articles": []})]
        with self.assertRaises(ValueError):
            collect(http)

    def test_utf8(self):
        article = replace(self.article, body="Tiếng Việt 🌿\n" * 2000)
        parts = split(article)
        self.assertTrue(all(len(p.text.encode()) <= 3900 for p in parts))
        self.assertEqual("".join(p.text.removeprefix(article.header) for p in parts), article.body)

    def test_delta(self):
        batch = [replace(self.article, id=i) for i in range(30)]
        self.assertEqual(self.execute(batch), Counts(30, 0, 0, 30, 30))
        self.assertEqual(self.execute(batch), Counts(skipped=30))
        batch[0] = replace(batch[0], body="changed")
        self.assertEqual(self.execute(batch), Counts(0, 1, 29, 1, 1))
        self.assertEqual(len(self.store.rows), 30)

    def test_resume_without_retiring_old_version_on_failure(self):
        self.execute([self.article])
        new = replace(self.article, body="a" * 5000)
        upload = self.store.upload

        def fail_second(chunk):
            if chunk.attributes["part"] == 1:
                raise TimeoutError()
            upload(chunk)

        with patch.object(self.store, "upload", fail_second), self.assertRaises(TimeoutError):
            self.execute([new])
        self.assertEqual([r["id"] for r in self.store.rows], ["1", "2"])
        self.assertEqual(self.execute([new]).files, 1)
        self.assertEqual([r["id"] for r in self.store.rows], ["2", "3"])

    @patch("modules.knowledge.service.time.sleep")
    def test_upload_waits_for_completion(self, sleep):
        http = Mock(headers={})
        http.request.side_effect = [response({"id": "file-1"}), response({"status": "in_progress"}),
                                    response({"status": "completed"})]
        OpenAIStore("fake", "vs_test", http).upload(split(self.article)[0])
        self.assertTrue(http.request.call_args.args[1].endswith("/vs_test/files/file-1"))
        sleep.assert_called_once()

    def test_failed_index(self):
        http = Mock(headers={})
        http.request.side_effect = [response({"id": "file-1"}), response({"status": "failed"})]
        with self.assertRaises(RuntimeError):
            OpenAIStore("fake", "vs_test", http).upload(split(self.article)[0])

    def test_missing_key(self):
        with self.assertRaises(ValueError):
            OpenAIStore("", "vs_test")
