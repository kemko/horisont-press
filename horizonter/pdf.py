"""A single print document. WeasyPrint owns line breaking, pagination and links."""

import os
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape, quoteattr

from .markup import Markup
from .model import Issue

STYLESHEET = Path(__file__).with_name("print.css")


def document(issue: Issue, layouts: dict[str, str] | None = None) -> str:
    layouts = layouts or {}
    targets = [f"#story-{i}" for i in range(1, len(issue.articles) + 1)]
    markup = Markup(issue, targets, "#toc")
    articles = []
    for target, article in markup.entries:
        style = "notices" if article.back_matter else layouts.get(article.url)
        cls = f" class={quoteattr(style)}" if style else ""
        articles.append(
            f'<article id="{target[1:]}"{cls} aria-label={quoteattr(article.label)}>'
            f"{markup.article(article)}</article>"
        )
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>{escape(issue.title)}</title>
<meta name="author" content="Astra Nova">
<link rel="stylesheet" href="{STYLESHEET.as_uri()}">
</head>
<body>
<div class="cover" aria-label={quoteattr(issue.title)}>
  <img src="{issue.assets[issue.cover].name}" alt={quoteattr(issue.title)}>
</div>
<section class="masthead">
  <p class="name">ГОРИЗОНТ</p>
  <p class="brand">MERIDIAN</p>
  <p class="genre">Сетевой научно-популярный<br>и фантастический журнал</p>
  <p class="number">№ {escape(issue.number)}</p>
  <p class="date">{escape(issue.date)}</p>
  <p class="publisher">Приложение к журналу «Меридиан»<br>Германия · Ганновер</p>
  <div class="credit">{markup.inline(issue.credit)}</div>
  <a href={quoteattr(issue.url)}>astra-nova.org</a>
</section>
<nav id="toc"><h1>Содержание</h1>{markup.contents()}</nav>
<div class="return"><a href="#toc">Содержание</a></div>
{"".join(articles)}
</body>
</html>"""


def _page_fractions(issue, proof):
    """WeasyPrint 70 reports an anchor rectangle for each fragment of an article."""
    anchors = {f"story-{i}": a.url for i, a in enumerate(issue.articles, 1)}
    fractions = {url: [] for url in anchors.values()}
    for page in proof.pages:
        for name, rect in page.anchors.items():
            if name in anchors:
                fractions[anchors[name]].append((rect[3] - rect[1]) / page.height)
    return fractions


def _paginate(issue, render):
    """Proof just the stories with a short final page, then regenerate the full TOC."""
    normal = render(issue, {})
    pages = _page_fractions(issue, normal)
    candidates = [
        a
        for a in issue.articles
        if not a.back_matter and len(pages[a.url]) > 1 and pages[a.url][-1] <= 0.20
    ]
    layouts = {}
    for style in ("tight", "compact"):
        if not candidates:
            break
        trial = replace(issue, articles=candidates)
        proof = render(trial, {a.url: style for a in candidates})
        for url, sizes in _page_fractions(trial, proof).items():
            if sizes and len(sizes) < len(pages[url]):
                layouts[url] = style
        candidates = [a for a in candidates if a.url not in layouts]
    return render(issue, layouts) if layouts else normal


def write(issue: Issue, path: Path) -> None:
    # Apple Silicon Homebrew is outside the default dynamic library search path.
    if sys.platform == "darwin" and Path("/opt/homebrew/lib/libpango-1.0.dylib").exists():
        os.environ.setdefault(
            "DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib:/usr/local/lib:/usr/lib"
        )

    from weasyprint import HTML, URLFetcher
    from weasyprint.urls import FatalURLFetchingError

    with TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "images").mkdir()
        for asset in issue.assets.values():
            (root / asset.name).write_bytes(asset.data)
        fetcher = URLFetcher(allowed_protocols={"file"}, fail_on_errors=True)
        cache = {}

        def render(edition, layouts):
            html = HTML(string=document(edition, layouts), base_url=root, url_fetcher=fetcher)
            return html.render(cache=cache)

        try:
            _paginate(issue, render).write_pdf(path)
        except FatalURLFetchingError as error:
            raise ValueError(f"Missing print resource: {error}") from error
