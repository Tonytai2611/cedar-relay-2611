from urllib.parse import urlsplit

from .external_dto import ZendeskArticle
from .normalizer import normalize

ROOT = "https://support.optisigns.com/api/v2/help_center"
FEED = ROOT + "/en-us/articles.json?page[size]=100"
SEARCH = ROOT + "/articles/search.json?query=youtube&locale=en-us"


def collect(http, minimum=30):
    """Collect a unique sample with a YouTube guide for the required demo question."""
    articles = {}
    visited = set()
    url = SEARCH
    while url and len(articles) < minimum:
        if url in visited or urlsplit(url).netloc != "support.optisigns.com" or not url.startswith("https://"):
            raise ValueError("Invalid or repeated pagination URL")
        visited.add(url)
        response = http.get(url, timeout=40)
        response.raise_for_status()
        page = response.json()
        search = url == SEARCH
        for row in page["results" if search else "articles"]:
            if row.get("draft") or (search and "youtube" not in row["title"].lower()):
                continue
            article = normalize(ZendeskArticle.parse(row))
            if article.body:
                articles[article.id] = article
            if len(articles) >= minimum:
                break
        url = FEED if search else (page.get("links", {}).get("next") or page.get("next_page"))
    if len(articles) < minimum or not any("youtube" in a.title.lower() for a in articles.values()):
        raise ValueError("Insufficient documents or missing YouTube guide")
    return list(articles.values())


def refresh(http, ids):
    """Keep tracking indexed articles that rolled off the first feed page."""
    for article_id in sorted(ids):
        response = http.get(f"{ROOT}/en-us/articles/{int(article_id)}.json", timeout=30)
        if response.status_code == 404:
            print(f"Unavailable article {article_id}, retaining previous version")
            continue
        response.raise_for_status()
        article = normalize(ZendeskArticle.parse(response.json()["article"]))
        if article.body:
            yield article
