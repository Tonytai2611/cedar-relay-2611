import argparse
import os
from dataclasses import asdict
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from modules.articles.service import collect, refresh
from modules.knowledge.service import OpenAIStore
from .service import Counts, inventory, sync


def run():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scrape-only", action="store_true")
    modes.add_argument("--ask")
    options = parser.parse_args()
    counts = Counts()
    try:
        store = None
        if not options.scrape_only:
            store = OpenAIStore(os.getenv("API_KEY") or os.getenv("OPENAI_API_KEY"),
                                os.getenv("VECTOR_STORE_ID", ""))
        if options.ask is not None:
            print(store.ask(options.ask, os.getenv("MODEL") or "gpt-4.1-mini"))
            return 0
        with requests.Session() as http:
            retries = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
            http.mount("https://", HTTPAdapter(max_retries=retries))
            articles = collect(http)
            index = inventory(store) if store else {}
            articles.extend(refresh(http, index.keys() - {a.id for a in articles}))

        output = Path("data/articles")
        output.mkdir(parents=True, exist_ok=True)
        for article in articles:
            (output / f"{article.id}.md").write_text(article.markdown, encoding="utf-8")
        print(f"scraped={len(articles)}", flush=True)
        if store:
            sync(articles, store, index, counts)
        return 0
    finally:
        if not options.scrape_only and options.ask is None:
            print(" ".join(f"{k}={v}" for k, v in asdict(counts).items()))
