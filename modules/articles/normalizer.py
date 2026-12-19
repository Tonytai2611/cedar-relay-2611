from bs4 import BeautifulSoup
from markdownify import markdownify

from .external_dto import ZendeskArticle
from .model import Article


def normalize(source: ZendeskArticle) -> Article:
    """Map the external Zendesk DTO to the application's normalized article model."""
    html = BeautifulSoup(source.body, "html.parser")
    # Remove page chrome before conversion so it cannot pollute retrieval results.
    for element in html.select("nav, aside.ad, .ads, .advertisement, script, style, [role=navigation]"):
        element.decompose()
    body = markdownify(str(html), heading_style="ATX", bullets="-", escape_underscores=False).strip()
    return Article(source.id, source.title, source.html_url, body)
