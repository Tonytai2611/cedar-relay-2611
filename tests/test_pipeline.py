import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS

from modules.articles.external_dto import ZendeskArticle
from modules.articles.normalizer import normalize
from modules.articles.service import collect, FEED
from modules.knowledge.internal_dto import split
from modules.knowledge.service import GeminiStore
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
        client = Mock()
        client.file_search_stores.upload_to_file_search_store.return_value = NS(done=False)
        client.operations.get.return_value = NS(done=True, error=None)
        GeminiStore("fake", "fileSearchStores/test", client).upload(split(self.article)[0])
        sleep.assert_called_once()
        client.operations.get.assert_called_once()

    def test_failed_index(self):
        client = Mock()
        client.file_search_stores.upload_to_file_search_store.return_value = NS(done=True, error="quota")
        with self.assertRaises(RuntimeError):
            GeminiStore("fake", "fileSearchStores/test", client).upload(split(self.article)[0])

    def test_missing_key(self):
        with self.assertRaises(ValueError):
            GeminiStore("", "fileSearchStores/test")

    def test_gemini_chunk_limit(self):
        article = replace(self.article, body="a b c " * 2000)
        parts = split(article)
        self.assertTrue(all(len(p.text.split()) <= 512 for p in parts))
        self.assertEqual("".join(p.text.removeprefix(article.header) for p in parts), article.body)
        client = Mock()
        client.file_search_stores.upload_to_file_search_store.return_value = NS(done=True, error=None)
        GeminiStore("fake", "fileSearchStores/test", client).upload(parts[0])
        config = client.file_search_stores.upload_to_file_search_store.call_args.kwargs["config"]
        self.assertEqual(config["chunking_config"]["white_space_config"]["max_tokens_per_chunk"], 512)

    def test_inventory_metadata(self):
        client = Mock()
        attrs = split(self.article)[0].attributes
        metadata = [NS(key=k, string_value=v if isinstance(v, str) else None,
                       numeric_value=v if isinstance(v, int) else None) for k, v in attrs.items()]
        client.file_search_stores.documents.list.return_value = [
            NS(name="doc", display_name="1-0.md", state="STATE_ACTIVE", custom_metadata=metadata)]
        rows = list(GeminiStore("fake", "fileSearchStores/test", client).files())
        self.assertEqual(rows, [dict(id="doc", attributes=attrs, status="completed")])

    def test_large_article_id_survives_provider_rounding(self):
        client = Mock()
        client.file_search_stores.documents.list.return_value = [
            NS(name="doc", display_name="360051014713-0.md", state="STATE_ACTIVE",
               custom_metadata=[NS(key="owner", string_value="cedar-v1", numeric_value=None),
                                NS(key="article", string_value=None, numeric_value=360051000000)])]
        row = list(GeminiStore("fake", "fileSearchStores/test", client).files())[0]
        self.assertEqual(row["attributes"]["article"], 360051014713)

    def test_delete_requires_own_store(self):
        store = GeminiStore("fake", "fileSearchStores/test", Mock())
        with self.assertRaises(ValueError):
            store.remove("fileSearchStores/other/documents/a")

    def test_ask_uses_store_and_prompt(self):
        from modules.knowledge.service import PROMPT
        client = Mock()
        context = NS(title="1-0.md", text=None)
        metadata = NS(grounding_chunks=[NS(retrieved_context=context)])
        client.models.generate_content.return_value = NS(
            text="Open Apps.", candidates=[NS(grounding_metadata=metadata)])
        store = GeminiStore("fake", "fileSearchStores/test", client)
        self.assertIn("Article URL:", store.ask("YouTube?", "gemini-3.5-flash-lite"))
        config = client.models.generate_content.call_args.kwargs["config"]
        self.assertEqual(config["system_instruction"], PROMPT)
        self.assertEqual(config["tools"][0]["file_search"]["file_search_store_names"], [store.store_id])
