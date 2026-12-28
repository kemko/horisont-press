"""Exercise the final PDF through its text, links and embedded images."""

import unittest
from dataclasses import replace
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from horisont_press import pdf
from horisont_press.images import asset
from horisont_press.model import Article, Block, Issue, Run


@unittest.skipUnless(find_spec("pymupdf"), "install the check extra to inspect rendered pages")
class PrintEdition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pymupdf

        url = "https://example.org/issue/"
        cover = BytesIO()
        exif = Image.Exif()
        exif[315] = "Photo credit"
        Image.new("RGB", (180, 240), "purple").save(cover, "JPEG", exif=exif, quality=95)
        first = Article(url + "one/", "Manuscript", "А. Автор", "Рассказ")
        second = Article(
            url + "two/", "Status quo", "", "Новости", blocks=[Block("p", [Run("Конец.")])]
        )
        cls.issue = Issue(
            url,
            "1 (99)",
            "январь 2028",
            "cover",
            [],
            [first, second],
            {"cover": asset(cover.getvalue(), 0, "Обложка")},
        )
        first.blocks = [
            Block(
                "p",
                [
                    Run(
                        "ность» испытывала преимущественно\xa0протестные\xa0ощущения — и готова была их выразить в борьбе против официального замысла."
                    )
                ],
            ),
            Block(
                "verse",
                [
                    Run(
                        "Стихотворная строка длиннее колонки и должна продолжаться с отступом\nДругая строка"
                    )
                ],
            ),
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "proof.pdf"
            pdf.write(cls.issue, path)
            cls.doc = pymupdf.open(stream=path.read_bytes(), filetype="pdf")
            cls.addClassCleanup(cls.doc.close)

    def test_new_page_and_navigation(self):
        self.assertIn("WeasyPrint", self.doc.metadata["producer"])
        destinations = [p for _, _, p in self.doc.get_toc()]
        self.assertEqual(destinations, [1, 3, 4, 5])
        self.assertEqual({link["page"] for link in self.doc[2].get_links()}, {3, 4})
        for i, article in enumerate(self.issue.articles, 3):
            page = self.doc[i]
            self.assertIn(article.title, page.get_text())
            self.assertTrue(any(link.get("page") == 2 for link in page.get_links()))

    def test_multiple_contents_pages(self):
        import pymupdf

        stories = [
            Article(
                f"{self.issue.url}{i}/",
                "Рубрика",
                "",
                f"Текст {i}",
                blocks=[Block("p", [Run("Один абзац.")])],
            )
            for i in range(42)
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "long-toc.pdf"
            pdf.write(replace(self.issue, articles=stories), path)
            with pymupdf.open(path) as doc:
                starts = [page for _, _, page in doc.get_toc()[2:]]
                self.assertGreater(starts[0], 4)
                self.assertEqual(starts, list(range(starts[0], len(doc) + 1)))
                links = {
                    link["page"] + 1 for p in range(2, starts[0] - 1) for link in doc[p].get_links()
                }
                self.assertEqual(sorted(links), starts)

    def test_russian_prose_in_column(self):
        rows = [" ".join(row.split()) for row in self.doc[3].get_text().splitlines()]
        self.assertTrue(any("испытывала преимущественно" in row for row in rows), rows)
        self.assertTrue(any("и готова" in row for row in rows), rows)

    def test_paragraph_gap_with_and_without_superscript(self):
        import pymupdf

        blocks = [
            Block("p", [Run("Ветрено, ветрено, ветрено.")]),
            Block("p", [Run("Слякотно, промозгло, бесприютно.\nИ не заметишь.")]),
            Block("p", [Run("Малышка Papillon"), Run("1", script="sup"), Run(" не ела два дня.")]),
            Block("p", [Run("Дальше " * 90)]),
            Block(
                "notes",
                children=[Block("rule"), Block("p", [Run("1", script="sup"), Run(" Мотылёк.")])],
            ),
        ]
        story = replace(self.issue.articles[0], blocks=blocks)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "spacing.pdf"
            pdf.write(replace(self.issue, articles=[story]), path)
            with pymupdf.open(path) as doc:
                page = doc[3]
                self.assertTrue(page.search_for("Мотылёк."))
                first, second, line, third = (
                    page.search_for(word)[0].y0
                    for word in ("Ветрено,", "Слякотно,", "И не заметишь.", "Малышка")
                )
                self.assertAlmostEqual(line - second, 12.8, delta=0.01)
                self.assertAlmostEqual(second - first, 16.4, delta=0.01)
                self.assertAlmostEqual(third - line, second - first, delta=0.01)

    def test_hyphenation_at_paragraph_end(self):
        import pymupdf

        text = "Сейчас уже говорят о поколении «ванпо» — «полного отказа» от всего, даже от идеи будущего."
        story = replace(
            self.issue.articles[0],
            blocks=[Block("p", [Run(text)]), Block("p", [Run("Текст. " * 100)])],
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "endings.pdf"
            pdf.write(replace(self.issue, articles=[story]), path)
            with pymupdf.open(path) as doc:
                rows = doc[3].get_text().splitlines()
                self.assertNotIn("го.", rows)
                self.assertTrue(any(row.endswith("щего.") for row in rows))

    def test_only_tighten_an_article_if_it_saves_a_page(self):
        import pymupdf

        # Fixed line counts make the experiment independent of word widths.
        # The first story fits normally, the next two need successively tighter
        # proofs, and the fourth still needs two pages even at the tightest setting.
        counts = [70, 101, 106, 110]
        stories = [
            replace(
                self.issue.articles[0],
                url=f"{self.issue.url}{count}/",
                title=f"Строк {count}",
                blocks=[Block("p", [Run("\n".join(["Строка."] * count))])],
            )
            for count in counts
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "proof.pdf"
            pdf.write(replace(self.issue, articles=stories), path)
            with pymupdf.open(path) as doc:
                starts = [p - 1 for _, _, p in doc.get_toc()[2:]]
                self.assertEqual(starts, [3, 4, 5, 6])
                self.assertEqual({link["page"] for link in doc[2].get_links()}, set(starts))
                self.assertEqual(len(doc), 8)
                for start, leading in zip(starts, [12.8, 12.25, 12, 12.8], strict=True):
                    first, second = doc[start].search_for("Строка.")[:2]
                    self.assertAlmostEqual(second.y0 - first.y0, leading, delta=0.01)
                self.assertEqual(sum(len(p.search_for("Строка.")) for p in doc), sum(counts))

    def test_inline_urls_keep_body_type(self):
        import pymupdf

        url = "https://example.org/"
        link = Run(url, link=url)
        story = replace(
            self.issue.articles[0],
            blocks=[
                Block("p", [Run("Рассказ "), link, Run(" продолжается.")]),
                Block("p", [Run("Текст.")]),
                Block("p", [link, Run(" Справочник")]),
                Block("p", [link, Run(" Указатель")]),
            ],
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "links.pdf"
            pdf.write(replace(self.issue, articles=[story]), path)
            with pymupdf.open(path) as doc:
                sizes = {
                    word: round(span["size"], 2)
                    for block in doc[3].get_text("dict", flags=0)["blocks"]
                    for line in block["lines"]
                    for span in line["spans"]
                    for word in span["text"].split()
                }
                self.assertEqual(sizes["продолжается."], sizes["Текст."])
                self.assertLess(sizes["Справочник"], sizes["Текст."])
                self.assertEqual(sizes["Справочник"], sizes["Указатель"])

    def test_verse_continuations(self):
        words = self.doc[3].get_text("words")
        positions = {word[4]: word[:2] for word in words}
        first, last, following = (positions[w] for w in ("Стихотворная", "отступом", "Другая"))
        self.assertLess(first[1], last[1])
        self.assertAlmostEqual(
            next(w[2] for w in words if w[4] == "отступом"), 286 if first[0] < 298 else 547, delta=1
        )
        self.assertGreater(last[0], first[0] + 10)
        self.assertAlmostEqual(first[0], following[0], delta=1)

    def test_mismatched_notes_stay_at_end(self):
        note = Block("p", [Run("1", script="sup"), Run(" Пояснение.")])
        story = replace(
            self.issue.articles[0],
            blocks=[
                Block("p", [Run("Слово"), Run("2", script="sup")]),
                Block("notes", children=[Block("rule"), note]),
            ],
        )
        html = pdf.document(replace(self.issue, articles=[story]))
        self.assertIn('<section class="notes">', html)
        self.assertNotIn('class="footnote"', html)

    def test_only_book_compass_posters_fill_the_frame(self):
        import pymupdf

        link = "https://example.org/book/"
        poster = Block("figure", images=["cover"], image_link=link)
        blocks = [
            Block("advert", children=[poster]),
            Block("advert", children=[replace(poster, image_link="")]),
            Block("advert", children=[replace(poster, runs=[Run("Описание")])]),
        ]
        books = replace(
            self.issue.articles[0], title="Книжный компас: информация для читателей", blocks=blocks
        )
        other = replace(
            self.issue.articles[1], title="Книжный компас путешественника", blocks=blocks
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "books.pdf"
            pdf.write(replace(self.issue, articles=[books, other]), path)
            with pymupdf.open(path) as doc:
                for page, compass in ((doc[3], True), (doc[4], False)):
                    images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
                    self.assertEqual(len(images), 3)
                    for i, image in enumerate(images):
                        box = min(
                            (d["rect"] for d in page.get_drawings() if d["rect"].contains(image)),
                            key=lambda r: r.get_area(),
                        )
                        if compass and i < 2:
                            for gap in image - box:
                                self.assertAlmostEqual(abs(gap), 0.6, delta=0.01)
                        else:
                            self.assertGreater(image.x0 - box.x0, 6)
                    self.assertTrue(
                        any(
                            area.get("uri") == link and area["from"].intersects(images[0])
                            for area in page.get_links()
                        )
                    )

    def test_figure_spacing_at_column_end(self):
        import pymupdf

        # 16 lines leave room for both captions at full size. One extra line
        # needs a 5% reduction. With 21 lines the gap is too small to justify it.
        # 67 lines put the same pair at the bottom of the right column.
        for lines, stacked, height in (
            (16, True, 180),
            (17, True, 171),
            (21, False, 180),
            (67, True, 162),
        ):
            with self.subTest(lines=lines), TemporaryDirectory() as directory:
                blocks = [
                    Block("p", [Run("\n".join(["Начало."] * lines))]),
                    Block("figure", [Run("Станция\nПеррон")], images=["cover"]),
                    Block("figure", [Run("Площадь")], images=["cover"]),
                    Block("p", [Run("Путешествие продолжается. " * 140)]),
                ]
                story = replace(self.issue.articles[0], blocks=blocks)
                path = Path(directory) / "figures.pdf"
                pdf.write(replace(self.issue, articles=[story]), path)
                with pymupdf.open(path) as doc:
                    page = doc[3]
                    first, second = (pymupdf.Rect(i["bbox"]) for i in page.get_image_info())
                    self.assertEqual(first.x0 == second.x0, stacked)
                    self.assertAlmostEqual(first.height, height, delta=0.1)
                    self.assertAlmostEqual(second.height, height, delta=0.1)
                    (caption,) = page.search_for("Площадь")
                    self.assertTrue(second.x0 < caption.x0 < second.x1)
                    self.assertGreater(caption.y0, second.y1)
                    if stacked:
                        (previous,) = page.search_for("Перрон")
                        self.assertAlmostEqual(second.y0 - previous.y1, 9, delta=1)

    def test_fitting_one_pair_frees_space_for_the_next(self):
        import pymupdf

        blocks = [
            Block("p", [Run("\n".join(["Начало."] * 17))]),
            Block("figure", [Run("Станция\nПеррон")], images=["cover"]),
            Block("figure", [Run("Площадь")], images=["cover"]),
            Block("p", [Run("\n".join(["Продолжение."] * 21))]),
            Block("figure", [Run("Общая подпись")], images=["cover", "cover"]),
            Block("p", [Run("Конец. " * 450)]),
        ]
        story = replace(self.issue.articles[0], blocks=blocks)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pairs.pdf"
            pdf.write(replace(self.issue, articles=[story]), path)
            with pymupdf.open(path) as doc:
                page = doc[3]
                images = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
                self.assertEqual(
                    [r.x0 > page.rect.width / 2 for r in images], [False, False, True, True]
                )
                self.assertTrue(all(144 <= r.height < 180 for r in images))
                self.assertGreater(page.search_for("Общая подпись")[0].y0, images[-1].y1)

    def test_shared_caption_fits_after_paragraph(self):
        import pymupdf

        # 19 lines require a small reduction. 25 would require more than 20%.
        # With 75 lines the paragraph ends in the second column.
        for lines, right, height in (
            (16, False, 180),
            (19, False, 176.4),
            (25, True, 180),
            (75, True, 160.2),
        ):
            with self.subTest(lines=lines), TemporaryDirectory() as directory:
                blocks = [
                    Block("p", [Run("\n".join(["Строка."] * lines))]),
                    Block("figure", [Run("Общая подпись")], images=["cover", "cover"]),
                    Block("p", [Run("Путешествие продолжается. " * 140)]),
                ]
                story = replace(self.issue.articles[0], blocks=blocks)
                path = Path(directory) / "pair.pdf"
                pdf.write(replace(self.issue, articles=[story]), path)
                with pymupdf.open(path) as doc:
                    page = doc[3]
                    first, second = (pymupdf.Rect(i["bbox"]) for i in page.get_image_info())
                    for rect in (first, second):
                        self.assertEqual(rect.x0 > page.rect.width / 2, right)
                        self.assertAlmostEqual(rect.height, height, delta=0.1)
                    self.assertAlmostEqual(second.y0 - first.y1, 9, delta=0.1)
                    (caption,) = page.search_for("Общая подпись")
                    self.assertTrue(second.x0 < caption.x0 < second.x1)
                    self.assertGreater(caption.y0, second.y1)

    def test_large_photos_keep_size_if_they_cannot_fit_together(self):
        import pymupdf

        # The first photo leaves a large gap, but closing it would take over 20%.
        photo = BytesIO()
        Image.new("RGB", (600, 800), "green").save(photo, "JPEG")
        blocks = [
            Block("p", [Run("\n".join(["Строка."] * 9))]),
            Block("figure", [Run("Станция")], images=["photo"]),
            Block("figure", [Run("Перрон")], images=["photo"]),
            Block("p", [Run("Путешествие продолжается. " * 140)]),
        ]
        story = replace(self.issue.articles[0], blocks=blocks)
        assets = dict(self.issue.assets, photo=asset(photo.getvalue(), 1, "Фото"))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "large.pdf"
            pdf.write(replace(self.issue, articles=[story], assets=assets), path)
            with pymupdf.open(path) as doc:
                first, second = (pymupdf.Rect(im["bbox"]) for im in doc[3].get_image_info())
                self.assertLess(first.x1, second.x0)
                for rect in (first, second):
                    self.assertAlmostEqual(rect.width, 238, delta=0.2)

    def test_cover_jpeg_embedded_without_reencoding(self):
        original = self.issue.assets[self.issue.cover]
        self.assertTrue(
            any(
                self.doc.xref_stream_raw(image[0]) == original.data
                for image in self.doc[0].get_images()
            )
        )

    def test_unreadable_resource_fails_build(self):
        with (
            TemporaryDirectory() as directory,
            patch.object(pdf, "STYLESHEET", Path(directory) / "missing.css"),
        ):
            with self.assertRaisesRegex(ValueError, "Missing print resource"):
                pdf.write(self.issue, Path(directory) / "broken.pdf")
