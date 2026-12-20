import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from modules.articles.service import collect, FEED
from modules.knowledge.citations import grounded_answer, NO_EVIDENCE
from modules.knowledge.service import GeminiStore
from modules.sync.controller import run
from tests.test_pipeline import response, SOURCE


def answer(text, *contexts):
    chunks = [NS(retrieved_context=c) for c in contexts]
    return NS(text=text, candidates=[NS(grounding_metadata=NS(grounding_chunks=chunks))])


class SubmissionTests(unittest.TestCase):
    def test_repeated_pagination_url(self):
        http = Mock()
        http.get.side_effect = [response({"results": []}),
                                response({"articles": [], "next_page": FEED})]
        with self.assertRaisesRegex(ValueError, "repeated"):
            collect(http)

    def test_empty_article_body(self):
        http = Mock()
        http.get.side_effect = [response({"results": [dict(vars(SOURCE), body=None)]}),
                                response({"articles": [dict(vars(SOURCE), id=2)]})]
        self.assertEqual([item.id for item in collect(http, 1)], [2])

    @patch.dict("os.environ", {"API_KEY": "dummy"}, clear=True)
    @patch("sys.argv", ["main.py"])
    @patch("modules.sync.controller.collect", return_value=[])
    @patch("modules.sync.controller.GeminiStore")
    def test_api_key_alias_bootstraps_store(self, factory, collect_mock):
        store = factory.return_value
        store.store_id = ""
        store.files.return_value = []
        store.create.return_value = "fileSearchStores/demo"
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(run(), 0)
        factory.assert_called_once_with("dummy", "")
        store.create.assert_called_once_with()
        self.assertEqual(store.store_id, "fileSearchStores/demo")
        self.assertIn("GEMINI_FILE_SEARCH_STORE=fileSearchStores/demo", output.getvalue())
        self.assertIn("status=SUCCESS", output.getvalue())

    @patch.dict("os.environ", {}, clear=True)
    @patch("sys.argv", ["main.py"])
    def test_failed_sync_logs_failure(self):
        with redirect_stdout(io.StringIO()) as output, self.assertRaises(ValueError):
            run()
        self.assertIn("status=FAILED", output.getvalue())

    def test_missing_store_on_ask(self):
        client = Mock()
        with self.assertRaises(ValueError):
            GeminiStore("dummy", client=client).ask("Question", "model")
        client.file_search_stores.create.assert_not_called()

    def test_missing_grounding(self):
        self.assertEqual(grounded_answer(answer("Unverified")), NO_EVIDENCE)
        self.assertEqual(grounded_answer(NS(candidates=[])), NO_EVIDENCE)

    def test_invalid_citation(self):
        result = answer("See https://support.optisigns.com/hc/en-us/articles/99",
                        NS(title="1-0.md", text=None))
        self.assertEqual(grounded_answer(result), NO_EVIDENCE)

    def test_inline_citation_is_rendered_once(self):
        url = "https://support.optisigns.com/hc/en-us/articles/1"
        result = answer(f"Open Apps.\n\nFor more details, see Article URL: {url}",
                        NS(title="1-0.md", text=None))
        self.assertEqual(grounded_answer(result), f"Open Apps.\n\nArticle URL: {url}")

    def test_citation_limit_and_deduplication(self):
        contexts = [NS(title=None, text=f"Article URL: https://support.optisigns.com/hc/en-us/articles/{i}-Guide")
                    for i in (1, 1, 2, 3, 4)]
        text = grounded_answer(answer("Open [Apps](https://example.org).", *contexts))
        self.assertEqual(text.count("Article URL:"), 3)
        self.assertIn("/3-Guide", text)
        self.assertNotIn("example.org", text)
