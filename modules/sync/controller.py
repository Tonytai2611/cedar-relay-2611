import argparse
import os
from time import monotonic
from dataclasses import asdict
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from modules.articles.service import collect, refresh
from modules.knowledge.service import GeminiStore
from .service import Counts, inventory, sync


def run():
    """CLI controller for one-shot ingestion, store creation, or a single question."""
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scrape-only", action="store_true")
    modes.add_argument("--ask")
    modes.add_argument("--create-store", action="store_true")
    options = parser.parse_args()
    counts = Counts()
    started = monotonic()
    status = "FAILED"
    try:
        store = None
        if not options.scrape_only:
            store = GeminiStore(os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY"),
                                os.getenv("GEMINI_FILE_SEARCH_STORE", ""))
        if options.create_store:
            print("GEMINI_FILE_SEARCH_STORE=" + store.create())
            return 0
        if options.ask is not None:
            print(store.ask(options.ask, os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"))
            return 0
        with requests.Session() as http:
            retries = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
            http.mount("https://", HTTPAdapter(max_retries=retries))
            articles = collect(http)
            # Bootstrap only after a successful scrape. Queries never create stores.
            if store and not store.store_id:
                store.store_id = store.create()
                print("GEMINI_FILE_SEARCH_STORE=" + store.store_id, flush=True)
            index = inventory(store) if store else {}
            # Previously indexed articles still need updates after leaving the sample feed.
            articles.extend(refresh(http, index.keys() - {a.id for a in articles}))

        output = Path("data/articles")
        output.mkdir(parents=True, exist_ok=True)
        for article in articles:
            (output / f"{article.id}.md").write_text(article.markdown, encoding="utf-8")
        print(f"scraped={len(articles)}", flush=True)
        if store:
            sync(articles, store, index, counts)
        status = "SUCCESS"
        return 0
    finally:
        if not options.scrape_only and not options.create_store and options.ask is None:
            summary = " ".join(f"{k}={v}" for k, v in asdict(counts).items())
            print(f"{summary} status={status} duration_s={monotonic() - started:.2f}", flush=True)
