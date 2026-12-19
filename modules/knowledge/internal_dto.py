from dataclasses import dataclass
from hashlib import sha256
import re

from modules.articles.model import Article


@dataclass(frozen=True)
class Chunk:
    name: str
    text: str
    attributes: dict


def split(article: Article):
    # Bound both upload bytes and Gemini's whitespace chunk size.
    budget = 3900 - len(article.header.encode())
    if budget < 256:
        raise ValueError("Article metadata too long")
    word_budget = 512 - len(article.header.split())
    if word_budget < 1:
        raise ValueError("Article metadata exceeds whitespace token budget")
    # Include the title and source URL in the revision hash, not just the body.
    digest = sha256(article.markdown.encode()).hexdigest()
    parts = []
    remaining = article.body
    while remaining:
        part = remaining[:budget].encode()[:budget].decode(errors="ignore")
        words = list(re.finditer(r"\S+", part))
        if len(words) > word_budget:
            part = part[:words[word_budget].start()]
        if len(part) < len(remaining):
            boundary = part.rfind("\n", len(part) // 2)
            if boundary >= 0:
                part = part[:boundary + 1]
        parts.append(part)
        remaining = remaining[len(part):]
    # Repeat the source header so every retrieved part can cite the original article.
    return [
        Chunk(f"{article.id}-{i}.md", article.header + part,
              dict(owner="cedar-v1", article=article.id, digest=digest, part=i, total=len(parts)))
        for i, part in enumerate(parts)
    ]
