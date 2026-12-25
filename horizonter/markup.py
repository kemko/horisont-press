"""Shared XHTML fragments for the print and reflowable editions."""

import re
from itertools import groupby
from xml.sax.saxutils import escape, quoteattr

from .model import Article, Block, Issue, Run, page_key


def prose(text: str) -> str:
    """Untie accidental WordPress spaces, then keep short Russian units together."""
    text = re.sub(r"(?<!\d)[\xa0\u202f]", " ", text)
    text = re.sub(r"(?i)\b(в|во|к|ко|с|со|у|о|об|от|по|на|за|из|до|не|и|а) +", "\\1\xa0", text)
    text = re.sub(r"(^[—–]|№|\b[А-ЯЁA-Z]\.) +", "\\1\xa0", text)
    return re.sub(r" +(?=[—–](?: |$))", "\xa0", text)


def headline(text: str) -> str:
    """Give the print stylesheet a chance to keep the last two words together."""
    words = prose(text).rsplit(" ", 2)
    if len(words) < 3:
        return escape(" ".join(words))
    lead, penultimate, last = words
    return f'{escape(lead)} <span class="title-end">{escape(penultimate)} {escape(last)}</span>'


class Markup:
    """Resolve links against the destinations chosen by each output format."""

    def __init__(self, issue: Issue, targets: list[str], toc: str):
        self.issue = issue
        self.entries = list(zip(targets, issue.articles, strict=True))
        self.links = {page_key(a.url): target for target, a in self.entries}
        self.toc = toc
        self.links[page_key(issue.url)] = toc

    def contents(self) -> str:
        rows = []
        for label, section in groupby(self.entries, lambda entry: entry[1].section):
            rows.append(f'<li><span class="section">{escape(label)}</span><ol>')
            for target, article in section:
                author = (
                    f"<strong>{escape(prose(article.author))}. </strong>" if article.author else ""
                )
                rows.append(
                    f"<li><a href={quoteattr(target)}>{author}{escape(prose(article.title))}</a></li>"
                )
            rows.append("</ol></li>")
        return "<ol>" + "".join(rows) + "</ol>"

    def article(self, article: Article) -> str:
        head = f'<p class="rubric"><a href={quoteattr(self.toc)}>{escape(article.section)}</a></p>'
        if article.author:
            head += f'<p class="author">{escape(prose(article.author))}</p>'
        title_class = ' class="long"' if any(len(w) > 14 for w in article.title.split()) else ""
        head += f"<h1{title_class}>{headline(article.title)}</h1>"
        head += "".join(self.block(b) for b in article.subtitles)
        if article.summary:
            head += f'<p class="summary">{escape(prose(article.summary))}</p>'
        parts = [f"<header>{head}</header>"]
        flow = "flow book-compass" if article.is_book_compass else "flow"
        for insert, blocks in groupby(article.blocks, lambda b: b.kind == "insert"):
            body = self._body(blocks, article)
            parts.append(body if insert else f'<div class="{flow}">{body}</div>')
        return "".join(parts)

    def _body(self, blocks, article):
        return "".join(self.block(b) for b in blocks)

    def _lines(self, runs: list[Run], verse: bool = False, *, paragraph: bool = False) -> list[str]:
        lines = [""]
        for index, run in enumerate(runs):
            final = paragraph and index == len(runs) - 1
            for i, part in enumerate(run.text.split("\n")):
                if i:
                    lines.append("")
                if part:
                    lines[-1] += self._span(run, part, verse, final)
        return lines

    def inline(self, runs: list[Run], verse: bool = False, *, paragraph: bool = False) -> str:
        lines = self._lines(runs, verse, paragraph=paragraph)
        if verse:
            return "".join(self.verse_line(line or "&#160;") for line in lines)
        return "<br/>".join(lines)

    def verse_line(self, line: str) -> str:
        return f"<p>{line}</p>"

    def _span(self, run: Run, text: str, verse: bool, final: bool) -> str:
        url = run.link and "://" in text
        if url:
            # Older readers ignore overflow-wrap. Break the display string only.
            text = re.sub(r"(?<=[/_.?&=-])(?=\w)", "\u200b", text)
        elif not run.link and not verse:
            text = prose(text)
        result = escape(text)
        if final and not run.link and not run.script:
            # Keep any nonbreaking spaces with the final word. The stylesheet
            # can request a longer suffix here without disabling hyphenation.
            start, space, end = result.rpartition(" ")
            if space and end:
                result = f'{start} <span class="last-word">{end}</span>'
        if run.red:
            result = f'<span class="red">{result}</span>'
        if run.bold:
            result = f"<strong>{result}</strong>"
        if run.italic:
            result = f"<em>{result}</em>"
        if run.script:
            result = f"<{run.script}>{result}</{run.script}>"
        if run.link:
            href = self.links.get(page_key(run.link), run.link)
            cls = ' class="url"' if url else ""
            result = f"<a{cls} href={quoteattr(href)}>{result}</a>"
        return result

    def block(self, block: Block, *, end_anchor: str = "") -> str:
        match block.kind:
            case "space":
                return '<div class="space" aria-hidden="true"></div>'
            case "rule":
                return "<hr/>"
            case "figure":
                return self._figure(block)
            case "advert":
                return self._advert(block)
            case "insert" | "notes":
                body = "".join(self.block(child) for child in block.children)
                return f'<section class="{block.kind}">{body}</section>'
            case "table":
                return self._table(block)
            case _:
                tag = {"heading": "h2", "subheading": "h3", "verse": "div"}.get(block.kind, "p")
                body = self.inline(
                    block.runs, verse=block.kind == "verse", paragraph=block.kind == "p"
                )
                if end_anchor:
                    body += f'<span class="paragraph-end" id="{end_anchor}"></span>'
                classes = block.kind
                if block.indent:
                    classes += " indent"
                if block.kind == "p" and block.runs:
                    # Reading lists open with the URL, bibliographies close with it.
                    if any(r.link and "://" in r.text for r in (block.runs[0], block.runs[-1])):
                        classes += " reference"
                return f'<{tag} class="{classes}">{body}</{tag}>'

    def _figure(self, block: Block, anchor: str = "") -> str:
        style = "pair" if len(block.images) > 1 else "single"
        figure_id = f' id="{anchor}"' if anchor else ""
        pictures = []
        for i, src in enumerate(block.images):
            image_id = f' id="{anchor}-img-{i}"' if anchor else ""
            image = self.issue.assets[src]
            picture = (
                f"<img{image_id} src={quoteattr(image.name)} alt={quoteattr(image.alt[:160])}/>"
            )
            if block.image_link:
                href = self.links.get(page_key(block.image_link), block.image_link)
                picture = f"<a href={quoteattr(href)}>{picture}</a>"
            pictures.append(picture)
        if block.runs:
            pictures.append(f"<figcaption>{self.inline(block.runs)}</figcaption>")
        return f'<figure{figure_id} class="{style}">{"".join(pictures)}</figure>'

    def _advert(self, block: Block) -> str:
        style = "ad"
        if any(c.text for c in block.children):
            style += " copy"
        elif len(block.children) == 1 and len(block.children[0].images) == 1:
            style += " poster"
        parts = []
        for child in block.children:
            if child.kind in ("heading", "subheading"):
                # A listing title belongs to the advert, outside the article outline.
                title = self.inline(child.runs)
                parts.append(f'<p class="{child.kind}"><strong>{title}</strong></p>')
            else:
                parts.append(self.block(child))
        return f'<div class="{style}">{"".join(parts)}</div>'

    def _table(self, block: Block) -> str:
        columns = max((sum(c.span for c in row.children) for row in block.children), default=1)
        rows = []
        for row in block.children:
            cells = []
            for cell in row.children:
                span = columns if len(row.children) == 1 else cell.span
                groups = groupby(self._lines(cell.runs), bool)
                text = "".join(
                    f"<p>{'<br/>'.join(lines)}</p>" for filled, lines in groups if filled
                )
                cells.append(f'<td colspan="{span}">{text}</td>')
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return f"<table><tbody>{''.join(rows)}</tbody></table>"
