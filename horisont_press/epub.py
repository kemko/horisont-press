"""Reflowable EPUB 3. The contents page also serves as the EPUB navigation document."""

import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .markup import Markup
from .progress import quiet

FONTS = Path(__file__).with_name("fonts")
CONTAINER = """<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles></container>"""


def xhtml(title, body, cls=""):
    return (
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'lang="ru" xml:lang="ru"><head><title>{escape(title)}</title>'
        f'<link rel="stylesheet" type="text/css" href="style.css"/></head>'
        f'<body class="{cls}">{body}</body></html>'
    )


def write(issue, path, *, report=quiet):
    report("Собираем EPUB")
    names = [f"story-{i:02}.xhtml" for i in range(1, len(issue.articles) + 1)]
    markup = Markup(issue, names, "nav.xhtml")
    toc = f'<p class="rubric">{escape(issue.title)}</p><nav epub:type="toc"><h1>Содержание</h1>'
    toc += markup.contents() + "</nav>"
    credit = markup.inline(issue.credit)
    toc += f'<p class="credit">{credit}</p><p class="note"><a href={quoteattr(issue.url)}>{escape(issue.title)}</a></p>'
    cover = issue.assets[issue.cover]
    content = {
        "cover.xhtml": xhtml(
            issue.title,
            f'<div epub:type="cover"><img src="{cover.name}" alt={quoteattr(issue.title)}/></div>',
            "cover",
        ),
        "nav.xhtml": xhtml("Содержание", toc),
    }
    for name, a in markup.entries:
        content[name] = xhtml(
            a.title, f'<article epub:type="chapter">{markup.article(a)}</article>'
        )

    with ZipFile(path, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        manifest, spine = [], []

        def add(name, mime, data, prop=""):
            uid = f"r{len(manifest)}"
            props = f' properties="{prop}"' if prop else ""
            manifest.append(f'<item id="{uid}" href="{name}" media-type="{mime}"{props}/>')
            if mime == "application/xhtml+xml":
                spine.append(f'<itemref idref="{uid}"/>')
            z.writestr("EPUB/" + name, data)

        for name, doc in content.items():
            add(name, "application/xhtml+xml", doc, "nav" if name == "nav.xhtml" else "")
        css = "".join(
            Path(__file__).with_name(name).read_text(encoding="utf-8")
            for name in ("fonts.css", "epub.css")
        )
        add("style.css", "text/css", css)
        for font in sorted(set(re.findall(r"fonts/([\w.-]+\.ttf)", css))):
            add("fonts/" + font, "font/ttf", (FONTS / font).read_bytes())
        for family in ("ptsans", "ptserif", "notosanssc"):
            name = family + "-OFL.txt"
            z.writestr("META-INF/" + name, (FONTS / name).read_bytes())
        for src, img in issue.assets.items():
            mime = "image/jpeg" if img.name.endswith("jpg") else "image/png"
            add(img.name, mime, img.data, "cover-image" if src == issue.cover else "")
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        opf = f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid" xml:lang="ru">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="uid">urn:uuid:{uuid5(NAMESPACE_URL, issue.url)}</dc:identifier>
<dc:title>{escape(issue.title)}</dc:title><dc:language>ru</dc:language>
<dc:publisher>Astra Nova</dc:publisher><dc:source>{escape(issue.url)}</dc:source>
<meta property="dcterms:modified">{now}</meta></metadata>
<manifest>{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>"""
        z.writestr("EPUB/package.opf", opf)
