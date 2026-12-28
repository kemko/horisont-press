"""A single print document. WeasyPrint owns line breaking, pagination and links."""

import os
import sys
from dataclasses import dataclass, replace
from itertools import groupby, pairwise
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape, quoteattr

from .markup import Markup
from .model import Issue
from .progress import quiet

STYLESHEET = Path(__file__).with_name("print.css")


class PrintMarkup(Markup):
    def __init__(self, issue, targets, wrapped):
        super().__init__(issue, targets, "#toc")
        self.wrapped = wrapped
        self.line_number = 0
        self.series = 0

    def _body(self, blocks, article):
        if article.back_matter:
            return super()._body(blocks, article)

        def single(b):
            return b.kind == "figure" and len(b.images) == 1 and not b.image_link

        def shared(b):
            return b.kind == "figure" and len(b.images) > 1 and b.runs and not b.image_link

        parts = []
        for photos, group in groupby(blocks, single):
            run = list(group)
            if photos and len(run) > 1:
                self.series += 1
                for i, block in enumerate(run):
                    parts.append(self._figure(block, f"photo-{self.series}-{i}"))
                continue

            # A shared caption moves with all its images. Measure the gap from
            # the last line of the previous paragraph, even if it spans columns.
            items = iter(enumerate(run))
            for i, block in items:
                if block.kind == "p" and i + 1 < len(run) and shared(run[i + 1]):
                    _, figure = next(items)
                    self.series += 1
                    parts.append(self.block(block, end_anchor=f"photo-{self.series}-0"))
                    parts.append(self._figure(figure, f"photo-{self.series}-1"))
                else:
                    parts.append(self.block(block))
        return "".join(parts)

    def verse_line(self, line: str) -> str:
        self.line_number += 1
        name = f"verse-{self.line_number}"
        cls = ' class="wrapped"' if name in self.wrapped else ""
        return f'<p id="{name}"{cls}>{line}</p>'


def _story(markup, article, story_id):
    """Move unambiguous numbered endnotes to their calls for print only."""
    body = markup.article(article)
    if not article.blocks or article.blocks[-1].kind != "notes":
        return body
    notes = article.blocks[-1]
    text = body.replace(markup.block(notes), "")
    for note in notes.children[1:]:  # skip the separator
        number = note.runs[0].text.strip()
        marker = f"<sup>{number}</sup>"
        if text.count(marker) != 1:
            return body
        key = f"{story_id}-{number}"
        text = text.replace(
            marker,
            f'<sup id="call-{key}">{number}</sup>'
            f'<span class="footnote" id="note-{key}">{markup.inline(note.runs)}</span>',
        )
    return text


def document(
    issue: Issue, layouts: dict[str, str] | None = None, right_notes=(), wrapped=(), photos=None
) -> str:
    layouts = layouts or {}
    targets = [f"#story-{i}" for i in range(1, len(issue.articles) + 1)]
    markup = PrintMarkup(issue, targets, wrapped)
    articles = []
    align = "".join(f"#{name} {{ margin-left: auto }}" for name in right_notes)
    for name, heights in (photos or {}).items():
        for i, height in enumerate(heights):
            align += f"#{name}-img-{i} {{ max-height: {height}px }}"
    for target, article in markup.entries:
        style = "notices" if article.back_matter else layouts.get(article.url)
        cls = f" class={quoteattr(style)}" if style else ""
        articles.append(
            f'<article id="{target[1:]}"{cls} aria-label={quoteattr(article.label)}>'
            f"{_story(markup, article, target[1:])}</article>"
        )
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>{escape(issue.title)}</title>
<meta name="author" content="Astra Nova">
<link rel="stylesheet" href="{STYLESHEET.as_uri()}">
<style>{align}</style>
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


@dataclass
class _Photo:
    """A figure or the paragraph-end marker preceding it (no image heights)."""

    name: str
    column: tuple[int, bool]
    top: float
    bottom: float
    heights: list[float]


def _photos(proof):
    for i, page in enumerate(proof.pages):
        for name, (x, top, _, bottom) in page.anchors.items():
            if name.startswith("photo-") and "-img-" not in name:
                heights = [
                    rect[3] - rect[1]
                    for key, rect in page.anchors.items()
                    if key.startswith(name + "-img-")
                ]
                yield _Photo(name, (i, x > page.width / 2), top, bottom, heights)


def _photo_fits(proof):
    """Try to close a large gap across one column or page break."""
    pt = 4 / 3  # WeasyPrint anchors use CSS pixels. Margins match print.css.
    for _, run in groupby(_photos(proof), lambda p: p.name.rsplit("-", 1)[0]):
        columns = [list(g) for _, g in groupby(run, lambda p: p.column)]
        for left, right in pairwise(columns):
            page = proof.pages[left[0].column[0]]
            bottom = page.height - 49 * pt
            if bottom - left[-1].bottom < 0.2 * page.height:
                continue
            # Keep both stacks' actual captions and gaps. A new join takes
            # 9pt and the final figure needs another 2pt below it.
            group = left + right
            required = right[-1].bottom - right[0].top + (9 + 2) * pt
            excess = required - (bottom - left[-1].bottom)
            images = sum(sum(p.heights) for p in group)
            if 0 < excess <= images * 0.20:
                # A single fixed block can fit more precisely than a reflowing series.
                step = 1 if not left[0].heights else 5
                percent = ceil(100 * excess / images / step) * step
                yield {p.name: [h * (1 - percent / 100) for h in p.heights] for p in group}


def _paginate(issue, render, report):
    """Proof just the stories with a short final page, then regenerate the full TOC."""
    normal = render(issue, {})
    pages = _page_fractions(issue, normal)
    candidates = [
        a
        for a in issue.articles
        if not a.back_matter
        and len(pages[a.url]) > 1
        and (pages[a.url][-1] <= 0.20 or (a.blocks and a.blocks[-1].image_link))
    ]
    layouts = {}
    for style in ("tight", "compact"):
        if not candidates:
            break
        report("Верстаем PDF", "проверяем переносы между страницами")
        trial = replace(issue, articles=candidates)
        proof = render(trial, {a.url: style for a in candidates})
        # A shorter proof is unusable if a note was pushed onto the next page.
        displaced = {
            name.removeprefix("call-").rsplit("-", 1)[0]
            for page in proof.pages
            for name in page.anchors
            if name.startswith("call-") and name.replace("call-", "note-") not in page.anchors
        }
        for i, (url, sizes) in enumerate(_page_fractions(trial, proof).items(), 1):
            if sizes and len(sizes) < len(pages[url]) and f"story-{i}" not in displaced:
                layouts[url] = style
        candidates = [a for a in candidates if a.url not in layouts]
    # Verse has the same measure and leading in every layout. A single line
    # is 12.6pt (16.8 CSS pixels), a wrapped one at least twice as high.
    wrapped = {
        name
        for page in normal.pages
        for name, rect in page.anchors.items()
        if name.startswith("verse-") and rect[3] - rect[1] > 24
    }
    proof = normal
    if layouts or wrapped:
        report("Верстаем PDF", "обновляем разбивку на страницы")
        proof = render(issue, layouts, wrapped=wrapped)
    fits = list(_photo_fits(proof))
    # Reflow can move a later series. Drop unsuccessful reductions and recheck.
    photos = {}
    tried = set()
    while fits:
        report("Верстаем PDF", "размещаем иллюстрации")
        trial = {k: v for fit in fits for k, v in fit.items()}
        tried.update(trial)
        candidate = render(issue, layouts, wrapped=wrapped, photos=trial)
        if len(candidate.pages) > len(proof.pages):
            break
        positions = {p.name: p.column for p in _photos(candidate)}
        kept = [
            fit
            for fit in fits
            if fit.keys() <= positions.keys() and len({positions[k] for k in fit}) == 1
        ]
        if kept != fits:
            fits = kept
            continue
        proof, photos = candidate, trial
        # Moving a series up may leave room for the next one. Never shrink
        # a photo twice or retry an unsuccessful reduction.
        extra = [fit for fit in _photo_fits(proof) if tried.isdisjoint(fit)]
        if not extra:
            break
        fits.extend(extra)
    # WeasyPrint reserves one footnote area per page. Align each fixed-width
    # note with its call without changing its line count or pagination.
    right_notes = [
        name.replace("call-", "note-")
        for page in proof.pages
        for name, rect in page.anchors.items()
        if name.startswith("call-") and rect[0] > page.width / 2
    ]
    if right_notes:
        report("Верстаем PDF", "выравниваем сноски")
        proof = render(issue, layouts, right_notes, wrapped, photos)
    return proof


def write(issue: Issue, path: Path, *, report=quiet) -> None:
    report("Верстаем PDF", "разбиваем текст на страницы")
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

        def render(edition, layouts, right_notes=(), wrapped=(), photos=None):
            html = HTML(
                string=document(edition, layouts, right_notes, wrapped, photos),
                base_url=root,
                url_fetcher=fetcher,
            )
            return html.render(cache=cache)

        try:
            proof = _paginate(issue, render, report)
            report("Записываем PDF", f"всего страниц — {len(proof.pages)}")
            proof.write_pdf(path)
        except FatalURLFetchingError as error:
            raise ValueError(f"Missing print resource: {error}") from error
