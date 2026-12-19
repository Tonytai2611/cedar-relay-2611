from dataclasses import dataclass


@dataclass(frozen=True)
class ZendeskArticle:
    id: int
    title: str
    html_url: str
    body: str

    @classmethod
    def parse(cls, row: dict):
        return cls(row["id"], row["title"].strip(), row["html_url"], row["body"] or "")
