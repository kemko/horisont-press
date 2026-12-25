"""Offline checks on real pages and exported files. See README for how to enable."""

import os
import re
import unittest
from io import BytesIO
from itertools import groupby
from pathlib import Path
from zipfile import ZipFile

from lxml import etree
from PIL import Image, IptcImagePlugin

from horizonter.core import collect
from horizonter.download import Cache

ROOT = Path(os.getenv("HORIZONTER_OUTPUT", "output"))
CACHE = Path(os.getenv("HORIZONTER_CACHE", ".cache"))


def normalized(s):
    return re.sub(r"[\s\u00ad\u200b-]", "", s)


def reading_text(a, printed):
    return (
        (a.section.upper() if printed else a.section)
        + a.author
        + a.title
        + "".join(b.text for b in a.subtitles)
        + a.summary
        + "".join(c.text for b in a.blocks for c in b.walk())
    )


@unittest.skipUnless(
    os.getenv("HORIZONTER_PROOF"), "requires both cached issues and check dependencies"
)
class Proof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.issues = {
            n: collect(
                f"https://astra-nova.org/issues/horisont/horisont-n-{n}/",
                Cache(CACHE, offline=True),
                optimize_images=False,
            )
            for n in (82, 86)
        }

    def test_full_issues(self):
        for n, issue in self.issues.items():
            self.assertEqual(
                len(issue.articles), 23 if n == 82 else 24
            )  # includes index back matter
            self.assertEqual(len(issue.assets), 117 if n == 82 else 105)
            self.assertIn("/2026/08/" if n == 82 else "/2026/12/", issue.cover)
            self.assertEqual(len({a.section for a in issue.articles[:-1]}), 4)
            self.assertTrue(
                all((a.section == "Manuscript") == (i == 0) for i, a in enumerate(issue.articles))
            )
            text = "".join(reading_text(a, False) for a in issue.articles)
            for unwanted in (
                "__ATA",
                "window.",
                "Вернуться к содержанию номера",
                "Добавить комментарий",
                "Авторский материал",
            ):
                self.assertNotIn(unwanted, text)
            books = next(a for a in issue.articles if a.title.startswith("Книжный компас"))
            self.assertTrue(all(b.kind == "advert" for b in books.blocks))
            covers = [s for b in books.walk() for s in b.images]
            self.assertEqual(len(covers), 40)
            self.assertEqual(len(set(covers)), 40)
            self.assertEqual(len(books.blocks), 41)
            for name in ("Сигтунском", "Сохрани мои письма", "Новое издание включает", "Крапивина"):
                ad = next(
                    b for b in books.blocks if any(name in child.text for child in b.children)
                )
                self.assertEqual(sum(len(c.images) for c in ad.children), 1)
            film = next(a for a in issue.articles if a.title.startswith("Перпендикулярное кино"))
            self.assertEqual(film.blocks[-1].kind, "advert")
            self.assertEqual(len(film.blocks[-1].children), 5)
        self.assertEqual(sum(b.kind == "table" for b in self.issues[86].articles[20].walk()), 12)

    def test_82_corrections(self):
        a = self.issues[82].articles
        self.assertIn("»: Дудочка.", a[2].title)
        self.assertGreaterEqual(sum(b.kind == "bold" for b in a[0].blocks), 10)
        for j in (2, 6, 7, 9):
            self.assertGreaterEqual(sum(b.kind == "space" for b in a[j - 1].blocks), 4)
        for j in (3, 5, 16):
            self.assertTrue(any(b.kind == "verse" and "\n" in b.text for b in a[j - 1].blocks))
        self.assertEqual(a[3].blocks[0].kind, "epigraph")
        for j in (10, 14, 15):
            self.assertTrue(
                any(r.bold and r.italic and "следует" in r.text for r in a[j - 1].blocks[-1].runs)
            )
        self.assertTrue(
            any(
                r.bold and "магнитного сигнала мозга" in r.text for b in a[9].blocks for r in b.runs
            )
        )
        self.assertTrue(
            any(r.italic and "Thylacinus" in r.text for b in a[10].blocks for r in b.runs)
        )
        for j in (10, 13):
            self.assertTrue({"heading", "subheading"} <= {b.kind for b in a[j - 1].blocks})
        for j in (13, 16, 21):
            self.assertTrue(a[j - 1].subtitles[0].runs[0].bold)
        korea = a[12].blocks
        self.assertEqual(sum(len(b.images) == 2 for b in korea), 5)
        self.assertEqual(next(b.kind for b in korea if "И на вокзале" in b.text), "figure")
        self.assertTrue(a[13].blocks[0].runs[0].bold)
        self.assertGreaterEqual(sum(b.kind == "quote" for b in a[13].blocks), 9)
        self.assertEqual(len(a[14].blocks[0].images), 2)
        self.assertIn("\n", a[14].blocks[0].text)
        self.assertGreaterEqual(sum(r.bold for b in a[17].blocks for r in b.runs), 8)
        for j in (20, 21, 22):
            self.assertTrue(next(b for b in a[j - 1].blocks if b.kind == "p").runs[0].italic)
        self.assertTrue(all(b.runs[0].bold and b.runs[0].italic for b in a[19].blocks[-2:]))

    def test_pdf(self):
        import pymupdf as fitz

        for n, issue in self.issues.items():
            with fitz.open(ROOT / f"pdf/horizont-{n}.pdf") as doc:
                destinations = [page for _, _, page in doc.get_toc()[2:]]
                self.assertEqual(len(destinations), len(issue.articles))
                # WeasyPrint emits hit areas for the row, author and generated folio.
                links = [link["page"] + 1 for link in doc[2].get_links()]
                self.assertEqual([target for target, _ in groupby(links)], destinations)
                numbers = [
                    int(t)
                    for x, y, r, b, t, *_ in doc[2].get_text("words")
                    if x > 520 and 80 < y < 792 and t.isdigit()
                ]
                self.assertEqual(numbers, destinations)
                self.assertEqual(destinations, sorted(set(destinations)))
                for i, article in enumerate(issue.articles):
                    start = destinations[i] - 1
                    stop = destinations[i + 1] - 1 if i + 1 < len(destinations) else len(doc)
                    article_text = "".join(
                        doc[p].get_text(clip=fitz.Rect(0, 51, 596, 795)) for p in range(start, stop)
                    )
                    self.assertTrue(
                        normalized(article_text) == normalized(reading_text(article, True)), (n, i)
                    )
                    first = doc[start].get_text("words", clip=fitz.Rect(0, 51, 596, 795))[0]
                    self.assertTrue(first[0] < 60 and first[1] < 80, (n, i, first))
                text = []
                images = []
                for page in doc:
                    images.extend((im["width"], im["height"]) for im in page.get_image_info())
                    if page.number < 3:
                        continue
                    body = page.get_text(clip=fitz.Rect(0, 51, 596, 795))
                    text.append(body)
                    self.assertTrue(any(link.get("page") == 2 for link in page.get_links()))
                    for left, right in ((0, 298), (298, 596)):
                        col = page.get_text(clip=fitz.Rect(left, 51, right, 795))
                        self.assertFalse(re.search(r"(?:\*\s*){3,}$", col), page.number + 1)
                    for x, y, r, b, t, *_ in page.get_text("words"):
                        self.assertTrue(
                            x >= 45 and r <= 551 and y >= 18 and b <= 824, (page.number + 1, t)
                        )
                expected = "".join(reading_text(a, True) for a in issue.articles)
                self.assertTrue(
                    normalized("".join(text)) == normalized(expected), f"Text mismatch in PDF {n}"
                )
                sources = [issue.cover] + [
                    src for a in issue.articles for b in a.walk() for src in b.images
                ]
                self.assertEqual(
                    images, [(issue.assets[src].width, issue.assets[src].height) for src in sources]
                )
                self.assertEqual(
                    destinations[-1], len(doc), "The closing notice should fit on one page"
                )
                if n == 82:
                    page = doc[destinations[20] - 1]
                    self.assertIn("Немирович-Данченко", page.get_text())

    def test_newspaper_insert_headings(self):
        import pymupdf as fitz

        article = self.issues[86].articles[20]
        insert = next(b for b in article.blocks if b.kind == "insert")
        self.assertEqual(insert.children[0].kind, "subheading")
        with fitz.open(ROOT / "pdf/horizont-86.pdf") as doc:
            start, stop = [page - 1 for _, _, page in doc.get_toc()[22:24]]
            pages = [normalized(doc[i].get_text()) for i in range(start, stop)]
            for heading, first_line in (
                ("РАЗНОЕ", "ВАКАНСИИ:"),
                ("КРЫЛАТЫЕ ЛОДКИ", "ФЛИНТ И МАНТЕЛЬ"),
            ):
                self.assertTrue(any(normalized(heading + first_line) in p for p in pages), heading)

    def test_seoul_photos_share_a_column(self):
        import pymupdf as fitz

        # Separate captions. Fitting the first photo onto the preceding
        # page would split this sequence just as moving the second one would.
        with fitz.open(ROOT / "pdf/horizont-82.pdf") as doc:
            station = normalized("на вокзале Сеула")
            page = next(p for p in doc if station in normalized(p.get_text()))
            first, second = (fitz.Rect(i["bbox"]) for i in page.get_image_info())
            self.assertLess(first.y1, second.y0)
            self.assertLess(max(first.x1, second.x1), page.rect.width / 2)
            left = normalized(page.get_text(clip=fitz.Rect(0, 51, page.rect.width / 2, 795)))
            self.assertIn(station, left)
            self.assertIn(normalized("Зато в кадр наконец попал ребенок"), left)

    def test_illustrations_keep_their_caption(self):
        import pymupdf as fitz

        for n, issue in self.issues.items():
            with fitz.open(ROOT / f"pdf/horizont-{n}.pdf") as doc:
                # The PDF proof also checks image dimensions in source order.
                pictures = iter(
                    (page.number, fitz.Rect(image["bbox"]))
                    for page in doc
                    for image in page.get_image_info()
                )
                next(pictures)  # cover
                for article in issue.articles:
                    for block in article.walk():
                        if not block.images:
                            continue
                        group = [next(pictures) for _ in block.images]
                        number, first = group[0]
                        page = doc[number]
                        left, right = 0, page.rect.width
                        if not article.back_matter:
                            middle = right / 2
                            left, right = (0, middle) if first.x0 < middle else (middle, right)
                        for other, rect in group:
                            self.assertEqual(other, number)
                            self.assertTrue(left <= rect.x0 < rect.x1 <= right)
                            self.assertTrue(62 <= rect.y0 < rect.y1 <= 794, (n, number + 1, rect))
                        if block.text:
                            below = fitz.Rect(left, group[-1][1].y1, right, 795)
                            text = normalized(page.get_text(clip=below))
                            self.assertTrue(
                                text.startswith(normalized(block.text)), (n, number + 1, block.text)
                            )

    def test_book_listings(self):
        import pymupdf as fitz

        for n, issue in self.issues.items():
            with fitz.open(ROOT / f"pdf/horizont-{n}.pdf") as doc:
                index = next(
                    i for i, a in enumerate(issue.articles) if a.title.startswith("Книжный компас")
                )
                starts = [p - 1 for _, _, p in doc.get_toc()[2:]]
                frames = []
                for page_number in range(starts[index], starts[index + 1]):
                    page = doc[page_number]
                    photos = page.get_image_info()
                    for drawing in page.get_drawings():
                        box = drawing["rect"]
                        # Ignore the full-width heading, running header and background.
                        if box.width > page.rect.width / 2 or box.height < 40:
                            continue
                        text = normalized(page.get_text(clip=box))
                        pictures = sum(box.contains(img["bbox"]) for img in photos)
                        frames.append((text, pictures))
                self.assertEqual(
                    frames,
                    [
                        (
                            normalized("".join(b.text for b in ad.walk())),
                            sum(len(b.images) for b in ad.walk()),
                        )
                        for ad in issue.articles[index].blocks
                    ],
                    n,
                )

    def test_pdf_keeps_optimized_jpegs(self):
        import pymupdf as fitz

        for n in self.issues:
            with (
                fitz.open(ROOT / f"pdf/horizont-{n}.pdf") as doc,
                ZipFile(ROOT / f"epub/horizont-{n}.epub") as z,
            ):
                embedded = {
                    doc.xref_stream_raw(xref)
                    for xref in {
                        image[0]
                        for page in doc
                        for image in page.get_images()
                        if image[8] == "DCTDecode"
                    }
                }
                for name in z.namelist():
                    if name.endswith(".jpg"):
                        self.assertTrue(z.read(name) in embedded, (n, name))

    def test_epub(self):
        import pymupdf as fitz

        for n, issue in self.issues.items():
            path = ROOT / f"epub/horizont-{n}.epub"
            with ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                for i, a in enumerate(issue.articles, 1):
                    root = etree.fromstring(z.read(f"EPUB/story-{i:02}.xhtml"))
                    text = "".join(root.find(".//{*}article").itertext())
                    self.assertTrue(normalized(text) == normalized(reading_text(a, False)), (n, i))
                    self.assertEqual(
                        [e.get("src") for e in root.findall(".//{*}img")],
                        [issue.assets[s].name for b in a.walk() for s in b.images],
                    )
                    for link in root.findall(".//{*}a"):
                        href = link.get("href")
                        if ":" not in href:
                            self.assertIn("EPUB/" + href, z.namelist())
                for asset in issue.assets.values():
                    data = z.read("EPUB/" + asset.name)
                    self.assertLessEqual(len(data), len(asset.data), asset.name)
                    with (
                        Image.open(BytesIO(asset.data)) as original,
                        Image.open(BytesIO(data)) as img,
                    ):
                        self.assertEqual(img.size, original.size)
                        self.assertTrue(
                            img.convert("RGBA").tobytes() == original.convert("RGBA").tobytes(),
                            asset.name,
                        )
                        self.assertEqual(
                            img.info.get("icc_profile"), original.info.get("icc_profile")
                        )
                        self.assertEqual(
                            IptcImagePlugin.getiptcinfo(img), IptcImagePlugin.getiptcinfo(original)
                        )
                        self.assertEqual(dict(img.getexif()), dict(original.getexif()))
            with fitz.open(path) as doc:
                for w, h, pt in ((415, 740, 14), (360, 640, 16)):
                    doc.layout(width=w, height=h, fontsize=pt)
                    for page in doc:
                        for x, _y, r, _b, t, *_ in page.get_text(
                            "words", clip=fitz.INFINITE_RECT()
                        ):
                            self.assertTrue(x >= 0 and r <= w, (n, w, page.number + 1, t))
