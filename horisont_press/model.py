"""Format-independent reading order, inline styles and local resources."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit


def page_key(url: str) -> tuple[str | None, str]:
    """Identify links to the same article despite escapes or trailing slashes."""
    parsed = urlsplit(url)
    return parsed.hostname, unquote(parsed.path).rstrip("/")


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    link: str = ""
    script: str = ""
    red: bool = False


@dataclass
class Block:
    kind: str
    runs: list[Run] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    children: list[Block] = field(default_factory=list)
    span: int = 1
    image_link: str = ""
    indent: bool = False

    @property
    def text(self):
        return "".join(r.text for r in self.runs)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class Article:
    url: str
    section: str
    author: str
    title: str
    summary: str = ""
    subtitles: list[Block] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    back_matter: bool = False

    @property
    def label(self):
        return (self.author.rstrip(".") + ". " if self.author else "") + self.title

    @property
    def is_book_compass(self) -> bool:
        return self.title.partition(":")[0].strip().casefold() == "книжный компас"

    def walk(self):
        for block in self.subtitles + self.blocks:
            yield from block.walk()


@dataclass
class Asset:
    name: str
    data: bytes
    width: int
    height: int
    alt: str


@dataclass
class Issue:
    url: str
    number: str
    date: str
    cover: str
    credit: list[Run]
    articles: list[Article]
    assets: dict[str, Asset] = field(default_factory=dict)

    @property
    def title(self):
        return f"Горизонт № {self.number}, {self.date}"
