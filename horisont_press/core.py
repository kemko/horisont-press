"""Translate the public WordPress pages into a single offline publication."""

from __future__ import annotations

import re
from dataclasses import replace
from urllib.parse import parse_qsl, urljoin, urlsplit, urlunsplit

from lxml import html

from . import issue_82, issue_86
from .images import asset
from .model import Article, Block, Issue, Run, page_key
from .progress import quiet

MONTHS = "январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
ISSUE_CORRECTIONS = {"8 (82)": issue_82.correct, "12 (86)": issue_86.correct}
NAV = re.compile(r"вернуться к содержанию|к содержанию номера", re.I)


def clean(text):
    return " ".join(text.split())


def document(data):
    page = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8", remove_comments=True))
    roots = page.xpath(
        '//article//*[contains(concat(" ",normalize-space(@class)," ")," entry-content ")]'
    )
    if not roots:
        raise ValueError("Page has no WordPress article content")
    root = roots[0]
    # An unclosed layout wrapper can put the comment form inside entry-content.
    for e in root.xpath(
        ".//script|.//style|.//noscript|.//form|.//iframe|.//aside|.//nav|"
        './/*[starts-with(@id,"atatags") or @id="respond" or @id="comments" or '
        'contains(@class,"sharedaddy") or contains(@class,"comment-respond") or '
        'contains(@class,"jp-relatedposts") or contains(@class,"jetpack-likes") or '
        'contains(translate(@style," ",""),"display:none")]'
    ):
        if e.getparent() is not None:
            e.drop_tree()
    titles = page.xpath('//article//*[contains(@class,"entry-title")]')
    return clean(titles[0].text_content()) if titles else "", root


def link_url(e, base):
    if e is None or e.tag != "a":
        return ""
    href = e.get("href", "").strip()
    link = urljoin(base, href) if href else ""
    return link if urlsplit(link).scheme in ("https", "http", "mailto") else ""


def inline(node, base):
    """Walk text and tails separately so nested links do not swallow punctuation."""
    result = []

    def emit(style, text):
        if text:
            result.append(replace(style, text=re.sub(r"[ \r\n\t]+", " ", text)))

    def visit(e, style):
        tag = e.tag
        if tag == "br":
            result.append(Run("\n"))
            return
        css = e.get("style", "").lower().replace(" ", "")
        if tag in ("strong", "b", "mark") or re.search(r"font-weight:(bold|[6-9]00)", css):
            style = replace(style, bold=True)
        if tag in ("em", "i", "cite") or "font-style:italic" in css:
            style = replace(style, italic=True)
        if tag in ("sup", "sub"):
            style = replace(style, script=tag)
        if "has-vivid-red-color" in e.classes:
            style = replace(style, red=True)
        if link := link_url(e, base):
            style = replace(style, link=link)
        if tag in ("div", "p") and e != node and result:
            result.append(Run("\n"))
        emit(style, e.text)
        for child in e:
            visit(child, style)
            emit(style, child.tail)

    visit(node, Run(""))
    while result and not result[0].text.strip():
        result.pop(0)
    while result and not result[-1].text.strip():
        result.pop()
    if result:
        result[0] = replace(result[0], text=result[0].text.lstrip())
        result[-1] = replace(result[-1], text=result[-1].text.rstrip())
    return result


def image_url(img, base):
    # Reused WP blocks can have stale data-orig-file, srcset and attachment IDs.
    src = img.get("src", "")
    if not src or src.startswith("data:"):
        src = img.get("data-src") or img.get("data-lazy-src")
    if not src:
        raise ValueError(f"Image without a source on {base}")
    parts = urlsplit(urljoin(base, src))
    if "/wp-content/uploads/" in parts.path and all(
        k in ("w", "h", "resize", "fit", "zoom", "quality") for k, _ in parse_qsl(parts.query)
    ):
        parts = parts._replace(query="")
    return urlunsplit(parts._replace(fragment=""))


def parse_index(url, data):
    title, root = document(data)
    match = re.search(r"№\s*(\d+)\s*\(\s*(\d+)\s*\)\D*(\d{4})", title)
    if not match:
        raise ValueError(f"Unrecognized Horizont issue heading: {title!r}")
    month, issue_id, year = match.groups()
    date = MONTHS[int(month) - 1] + " " + year if 1 <= int(month) <= 12 else year
    cover = root.find(".//img")
    if cover is None:
        raise ValueError("No cover found")
    credit = next((f.find(".//figcaption") for f in cover.iterancestors("figure")), None)
    issue = Issue(
        url,
        f"{month} ({issue_id})",
        date,
        image_url(cover, url),
        inline(credit, url) if credit is not None else [],
        [],
    )
    host, index_path = page_key(url)
    section = None
    seen = set()
    extras = []
    for e in root.iter():
        if e.tag in HEADINGS:
            name = clean("".join(r.text for r in inline(e, url)).replace("\n", ". "))
            if name.lower().strip(" :") == "содержание":
                section = ""
            elif section is not None:
                section = name
        elif e.tag == "hr" and extras and extras[-1].kind != "rule":
            extras.append(Block("rule"))
        elif section is not None and e.tag in ("p", "li"):
            runs = inline(e, url)
            if not runs:
                continue
            first, _, summary = "".join(r.text for r in runs).partition("\n")
            link = next(
                (
                    r.link
                    for r in runs
                    if r.link
                    and page_key(r.link)[0] == host
                    and page_key(r.link)[1].startswith(index_path + "/")
                ),
                "",
            )
            if not link:
                extras.append(Block("p", runs))
                continue
            if page_key(link) in seen:
                continue
            seen.add(page_key(link))
            author = clean(
                "".join(
                    r.text for r in runs[: next(i for i, r in enumerate(runs) if r.link == link)]
                )
            ).rstrip(".")
            name = clean(first.removeprefix(author).lstrip(" .") if author else first)
            issue.articles.append(Article(link, section, author, name, clean(summary)))
        elif section is not None and e.tag == "figure" and e.find(".//img") is not None:
            extras.append(figure(e, url))
    if not issue.articles:
        raise ValueError(f"No issue articles found in the contents of {url}")
    if extras and extras[-1].kind == "rule":
        extras.pop()
    if extras:
        issue.articles.append(
            Article(url + "#end", "От редакции", "", "Объявления", blocks=extras, back_matter=True)
        )
    return issue


def figure(e, url):
    caption = e.find(".//figcaption")
    images = [image_url(img, url) for img in e.iter("img")]
    block = Block("figure", inline(caption, url) if caption is not None else [], images)
    if len(images) == 1:
        link = link_url(next(e.iter("img")).getparent(), url)
        if link and page_key(link) != page_key(images[0]):
            block.image_link = link
    return block


def elements(root):
    """Flatten layout wrappers only. A figure or table owns its entire subtree."""
    for e in root:
        if e.tag in ("div", "section", "main", "article"):
            if not any(
                c.tag in HEADINGS
                or c.tag
                in ("div", "p", "section", "figure", "ul", "ol", "hr", "table", "blockquote")
                for c in e
            ) and clean(e.text_content()):
                yield e
            else:
                yield from elements(e)
        else:
            yield e


def classify(e, base):
    if e.tag in ("br", "hr"):
        yield Block("space" if e.tag == "br" else "rule")
        return
    if e.tag in ("table", "figure") and (e.tag == "table" or e.find(".//table") is not None):
        rows = [
            Block(
                "row",
                children=[
                    Block("cell", inline(c, base), span=int(c.get("colspan", 1)))
                    for c in tr
                    if c.tag in ("td", "th")
                ],
            )
            for tr in e.iter("tr")
        ]
        yield Block("table", children=rows)
        return
    if e.tag == "blockquote" and e.find("./p") is not None:
        for p in e:
            yield Block("quote", inline(p, base))
        return
    if e.tag in ("ul", "ol"):
        for i, li in enumerate(e.iterchildren("li"), 1):
            yield Block("item", [Run(f"{i}. " if e.tag == "ol" else "• ")] + inline(li, base))
        return
    if e.tag == "img" or e.find(".//img") is not None:
        yield figure(e, base)
        if e.tag == "figure":
            return
    runs = inline(e, base)
    text = "".join(r.text for r in runs)
    if not text:
        if e.tag == "p":
            yield Block("space")
        return
    align = e.get("class", "") + " " + e.get("style", "")
    if e.tag in HEADINGS:
        kind = "heading" if e.tag <= "h4" else "subheading"
    elif re.fullmatch(r"(?:\*\s*){3,}", text):
        kind = "stars"
    elif "right" in align:
        kind = "epigraph"
    elif e.tag == "blockquote":
        kind = "quote"
    elif "\n" in text:
        # A verse quotation and the author's reply can share a WordPress paragraph.
        if (
            text.count("\n") >= 2
            and runs[-2].text == "\n"
            and not runs[-1].italic
            and runs[-1].text.startswith("—")
            and all(r.italic for r in runs[:-2] if r.text.strip())
        ):
            yield Block("verse", runs[:-2])
            yield Block("p", runs[-1:])
            return
        kind = "verse"
    elif "center" in align:
        kind = "center"
    elif all(r.bold for r in runs if r.text.strip()) and len(text) < 180:
        kind = "bold"
    else:
        kind = "p"
    yield Block(kind, runs)


def listings(blocks):
    """WP switches from explicit rules to one figure per book deep in the listing."""
    group = []
    for i, b in enumerate(blocks):
        if b.kind == "space":
            continue
        has_image = any(x.images for x in group)
        opens_listing = b.kind == "subheading" and i + 1 < len(blocks) and blocks[i + 1].images
        if b.kind == "rule" or (has_image and (b.images or opens_listing)):
            if group:
                yield Block("advert", children=group)
            group = []
        if b.kind != "rule":
            # Some shop links are marked h1 purely to set a small point size.
            if b.kind == "heading" and any(r.link for r in b.runs):
                b.kind = "p"
            group.append(b)
    if group:
        yield Block("advert", children=group)


def italic_passages(blocks):
    """Keep paragraph indents across a passage of italics and its closing gap."""

    def italic(block):
        return block.kind == "p" and all(r.italic for r in block.runs if r.text.strip())

    count = 0
    for i, block in enumerate(blocks):
        if italic(block):
            if (
                i
                and blocks[i - 1].kind == "subheading"
                and i + 1 < len(blocks)
                and italic(blocks[i + 1])
            ):
                block = replace(block, indent=True)
            count += 1
        else:
            if count >= 2 and block.kind == "p":
                yield Block("space")
                block = replace(block, indent=True)
            count = 0
        yield block


def parse_article(article, data, *, correction=None):
    _, root = document(data)
    article.subtitles.clear()
    nodes = list(elements(root))
    nav = next(
        (i for i, e in enumerate(nodes) if e.tag == "p" and NAV.match(clean(e.text_content()))), -1
    )
    if nav >= 0:
        for e in nodes[:nav]:
            for b in classify(e, article.url):
                if b.text:
                    b.kind = "subtitle"
                    article.subtitles.append(b)
        nodes[nav].drop_tree()
        nodes = nodes[nav + 1 :]
    blocks = [b for e in nodes for b in classify(e, article.url)]
    if article.is_book_compass:
        article.blocks = list(listings(blocks))
    else:
        # A small house advert following the film column is one indivisible unit.
        last_rule = max((i for i, b in enumerate(blocks) if b.kind == "rule"), default=-1)
        if last_rule >= 0:
            tail = blocks[last_rule + 1 :]
            if any(b.images for b in tail) and any(
                "ridero.ru" in r.link for b in tail for r in b.runs
            ):
                blocks[last_rule:] = list(listings(tail))
        article.blocks = group_blocks(blocks)
        if correction:
            correction(article)
        article.blocks = list(italic_passages(article.blocks))
    if not article.blocks:
        raise ValueError(f"No readable content at {article.url}")
    # Fail closed on markup changes instead of quietly losing a caption, ad or tail.
    source_text = "".join(root.text_content().split())
    model_text = "".join(
        "".join(r.text for r in (b.runs[1:] if b.kind == "item" else b.runs))
        for b in article.walk()
    )
    if source_text != "".join(model_text.split()):
        raise ValueError(f"Extracted text differs from the source at {article.url}")
    if [image_url(img, article.url) for img in root.iter("img")] != [
        src for b in article.walk() for src in b.images
    ]:
        raise ValueError(f"Image order differs from the source at {article.url}")


def group_blocks(blocks):
    out = []
    for b in blocks:
        prev = out[-1] if out else None
        if b.kind == "space":
            if prev and prev.kind not in ("space", "heading", "subheading", "rule", "stars"):
                out.append(b)
        elif (
            prev
            and prev.kind in ("rule", "notes")
            and b.kind == "p"
            and b.runs
            and b.runs[0].script == "sup"
            and b.runs[0].text.strip().isdigit()
        ):
            if prev.kind == "rule":
                out[-1] = Block("notes", children=[prev])
            out[-1].children.append(b)
        elif b.kind == "table" and prev and prev.kind == "insert":
            prev.children.append(b)
        elif b.kind == "table" and any("\n\n" in c.text for c in b.walk()):
            # Consecutive tables with paragraphs in their cells form a newspaper insert.
            heading = [out.pop()] if prev and prev.kind in ("heading", "subheading") else []
            out.append(Block("insert", children=[*heading, b]))
        elif (
            prev
            and prev.images
            and not prev.runs
            and b.images
            and b.runs
            and not (prev.image_link or b.image_link)
        ):
            prev.images.extend(b.images)
            prev.runs = b.runs
        elif (
            prev
            and prev.images
            and not prev.runs
            and b.kind == "p"
            and len(b.text) <= 300
            and all(r.italic for r in b.runs if r.text.strip())
        ):
            prev.runs = b.runs
        else:
            out.append(b)
    while out and out[-1].kind == "space":
        out.pop()
    return out


def collect(url, cache, *, optimize_images=True, report=quiet):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Expected a public HTTP(S) issue index URL")
    url = urlunsplit(parts._replace(path=parts.path.rstrip("/") + "/", query="", fragment=""))
    report("Читаем оглавление")
    issue = parse_index(url, cache.get(url))
    correction = ISSUE_CORRECTIONS.get(issue.number)
    pages = cache.many(
        (a.url for a in issue.articles if not a.blocks),
        on_progress=lambda n, total: report("Загружаем статьи", done=n, total=total),
    )
    for a in issue.articles:
        if not a.blocks:
            parse_article(a, pages[a.url], correction=correction)
    images = {issue.cover: issue.title}
    for a in issue.articles:
        for b in a.walk():
            for src in b.images:
                images.setdefault(src, b.text or a.title)
    files = cache.many(
        images, on_progress=lambda n, total: report("Загружаем изображения", done=n, total=total)
    )
    report("Обрабатываем изображения", total=len(files))
    for i, (src, data) in enumerate(files.items()):
        try:
            issue.assets[src] = asset(data, i, images[src], optimize=optimize_images)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Unreadable image at {src}") from exc
        report("Обрабатываем изображения", done=i + 1, total=len(files))
    return issue
