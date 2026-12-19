from dataclasses import dataclass


@dataclass(frozen=True)
class Article:
    id: int
    title: str
    url: str
    body: str

    @property
    def header(self):
        return f"# {self.title}\n\nArticle URL: {self.url}\n\n"

    @property
    def markdown(self):
        return self.header + self.body + "\n"
