from dataclasses import dataclass
from hashlib import sha256

from modules.articles.model import Article


@dataclass(frozen=True)
class Chunk:
    name: str
    text: str
    attributes: dict


def split(article: Article):
    # A byte-level tokenizer cannot produce more ordinary tokens than UTF-8 bytes.
    budget = 3900 - len(article.header.encode())
    if budget < 256:
        raise ValueError("Article metadata too long")
    digest = sha256(article.markdown.encode()).hexdigest()
    parts = []
    remaining = article.body
    while remaining:
        part = remaining[:budget].encode()[:budget].decode(errors="ignore")
        if len(part) < len(remaining):
            boundary = part.rfind("\n", len(part) // 2)
            if boundary >= 0:
                part = part[:boundary + 1]
        parts.append(part)
        remaining = remaining[len(part):]
    return [
        Chunk(f"{article.id}-{i}.md", article.header + part,
              dict(owner="cedar-v1", article=article.id, digest=digest, part=i, total=len(parts)))
        for i, part in enumerate(parts)
    ]
