import unittest
from contextlib import redirect_stderr
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from fontTools.ttLib import TTFont
from lxml import etree
from PIL import Image

from horisont_press import epub, pdf
from horisont_press.__main__ import build
from horisont_press.core import collect, parse_article
from horisont_press.download import Cache
from horisont_press.markup import Markup, prose
from horisont_press.model import Article, Run

URL = "https://example.org/issues/horisont/horisont-n-99/"


def page(content):
    return f"""<article><h1 class="entry-title">«Горизонт», № 1(99), 2028</h1>
    <div class="entry-content">{content}<div id="atatags-x"><script>__ATA.cmd</script></div>
    <div class="sharedaddy">Share</div><div id="respond">Comment</div></div></article>""".encode()


class Example(Cache):
    workers = 1

    def __init__(self):
        self.pages = {
            URL: page("""<figure><img src="/cover.jpg" data-orig-file="/wrong.jpg">
            <figcaption>Обложка к <a href="one/">рассказу</a></figcaption></figure>
            <p><a href="archive/">Архив</a></p>
            <h2>Содержание</h2><h4>Manuscript</h4>
            <p>А. Иванов. <a href="one/">Цикл: Часть I</a><br><em>Описание</em></p>
            <h4><strong>Pro et contra<br><em>Статьи</em></strong></h4>
            <p><a href="two/">Книжный компас</a></p>"""),
            URL + "one/": page("""<p><b><em>Подзаголовок</em></b></p><br>
            <p>Вернуться к содержанию номера</p>
            <h3>Раздел</h3><h5>Тема</h5><p><strong>Текст <i>курсив</i></strong> и хвост.</p>
            <br><br><p class="has-text-align-right"><em>Эпиграф.</em></p>
            <p>Первая<br>Вторая</p><p>* * *</p><p>После.</p>
            <blockquote><p>А</p><p>Б</p></blockquote>
            <figure><img src="/a.jpg"></figure><figure><img src="/b.jpg">
            <figcaption>Фото<br>Снимки</figcaption></figure>
            <figure><table><tr><td colspan="2">Заголовок</td></tr>
            <tr><td>Раз</td><td>Два</td></tr></table></figure>"""),
            URL + "two/": page("""<hr><p>Начало</p><div class="wp-block-media-text">
            <figure><img src="/wp-content/uploads/cover1.jpg?w=12" data-orig-file="/wrong.jpg"></figure>
            <div><p>Первое описание</p><p><a href="https://store.example/">Купить</a></p></div>
            <figure><img src="/cover2.jpg" data-orig-file="/wrong.jpg">
            <figcaption>Второе описание</figcaption></figure></div>"""),
        }
        for i, name in enumerate(
            ("cover.jpg", "a.jpg", "b.jpg", "wp-content/uploads/cover1.jpg", "cover2.jpg")
        ):
            buf = BytesIO()
            Image.new("RGB", (60, 90), (i * 30, 45, 100)).save(buf, "JPEG")
            self.pages["https://example.org/" + name] = buf.getvalue()

    def get(self, url):
        return self.pages[url]


class Conversion(unittest.TestCase):
    def setUp(self):
        self.issue = collect(URL.rstrip("/") + "#contents", Example())
        self.story, self.books = self.issue.articles

    def test_index(self):
        self.assertEqual(self.issue.number, "1 (99)")
        self.assertEqual(self.story.label, "А. Иванов. Цикл: Часть I")
        self.assertEqual(self.story.summary, "Описание")
        self.assertEqual(self.books.section, "Pro et contra. Статьи")
        self.assertEqual(self.story.subtitles[0].text, "Подзаголовок")
        self.assertEqual(len(self.issue.assets), 5)

    def test_semantics(self):
        blocks = self.story.blocks
        self.assertEqual(
            [b.kind for b in blocks],
            [
                "heading",
                "subheading",
                "p",
                "space",
                "epigraph",
                "verse",
                "stars",
                "p",
                "quote",
                "quote",
                "figure",
                "table",
            ],
        )
        self.assertEqual(blocks[2].runs[1], Run("курсив", bold=True, italic=True))
        self.assertEqual(blocks[2].text, "Текст курсив и хвост.")
        self.assertEqual(blocks[5].text, "Первая\nВторая")
        self.assertEqual(blocks[10].text, "Фото\nСнимки")
        self.assertEqual(len(blocks[10].images), 2)
        self.assertEqual(blocks[11].children[0].children[0].span, 2)
        self.assertEqual(len(self.books.blocks), 2)
        self.assertEqual(
            [b.text for b in self.books.blocks[0].children],
            ["Начало", "", "Первое описание", "Купить"],
        )
        self.assertEqual(self.books.blocks[1].children[0].text, "Второе описание")

    def test_progress_counts_completed_items_and_stops_on_failure(self):
        events = []

        def report(stage, *, done=0, total=0):
            events.append((stage, done, total))

        source = Example()
        del source.pages["https://example.org/b.jpg"]
        with self.assertRaises(KeyError):
            collect(URL, source, report=report)
        self.assertEqual(
            events,
            [
                ("Читаем оглавление", 0, 0),
                ("Загружаем статьи", 0, 2),
                ("Загружаем статьи", 1, 2),
                ("Загружаем статьи", 2, 2),
                ("Загружаем изображения", 0, 5),
                ("Загружаем изображения", 1, 5),
                ("Загружаем изображения", 2, 5),
            ],
        )

    def test_reading_files(self):
        with TemporaryDirectory() as dest:
            with redirect_stderr(StringIO()) as log:
                epub, pdf = build(URL, Example(), Path(dest), ["epub", "pdf"])
            stages = [line.split("] ")[1].split(" · ")[0] for line in log.getvalue().splitlines()]
            self.assertEqual(
                stages,
                [
                    "Читаем оглавление",
                    "Загружаем статьи",
                    "Загружаем изображения",
                    "Обрабатываем изображения",
                    "Собираем EPUB",
                    "Верстаем PDF",
                    "Записываем PDF",
                    "Номер готов",
                ],
            )
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
            with ZipFile(epub) as z:
                self.assertEqual(z.namelist()[0], "mimetype")
                self.assertEqual(z.getinfo("mimetype").compress_type, ZIP_STORED)
                for name in z.namelist():
                    if name.endswith((".xhtml", ".opf", ".xml")):
                        etree.fromstring(z.read(name))
                html = z.read("EPUB/story-01.xhtml").decode()
                self.assertLess(html.index("Подзаголовок"), html.index("Описание"))
                self.assertNotIn("__ATA", html)
                self.assertIn("<strong>", html)
                self.assertIn('class="pair"', html)
                self.assertIn('href="story-01.xhtml"', z.read("EPUB/nav.xhtml").decode())

    def test_bundled_fallback_covers_issue_85(self):
        text = "城市已建成"
        parse_article(self.story, page(f"<p>{text}</p>"))
        with TemporaryDirectory() as dest:
            with self.assertNoLogs("weasyprint", level="WARNING"):
                pdf.write(self.issue, Path(dest) / "proof.pdf")
            path = Path(dest) / "proof.epub"
            epub.write(self.issue, path)
            with ZipFile(path) as book:
                self.assertIn(text, book.read("EPUB/story-01.xhtml").decode())
                # System fonts can mask missing glyphs in the PDF on developer machines.
                with TTFont(BytesIO(book.read("EPUB/fonts/fallback.ttf"))) as font:
                    for char in "―′龍" + text:
                        self.assertIn(ord(char), font.getBestCmap(), char)

    def test_verse_can_end_inside_a_paragraph(self):
        parse_article(self.story, page("<p><em>Строка<br>Вторая</em><br>— продолжение.</p>"))
        self.assertEqual(
            [(b.kind, b.text) for b in self.story.blocks],
            [("verse", "Строка\nВторая"), ("p", "— продолжение.")],
        )

    def test_space_only_after_consecutive_italic_paragraphs(self):
        parse_article(
            self.story,
            page(
                "<p><em>А</em></p><p>Б</p><h5>Раздел</h5>"
                "<p><em>В</em></p><p><i>Г</i></p><p>Д</p>"
                "<p><i>Е</i></p><p><i>Ж</i></p><br><p>З</p>"
            ),
        )
        self.assertEqual(
            [b.text for b in self.story.blocks],
            ["А", "Б", "Раздел", "В", "Г", "", "Д", "Е", "Ж", "", "З"],
        )
        # An explicit break before З still starts a new section without an indent.
        self.assertEqual([b.text for b in self.story.blocks if b.indent], ["В", "Д"])

    def test_linked_image_and_inline_color(self):
        parse_article(
            self.story,
            page(
                '<p><strong>А<mark class="has-vivid-red-color">Б</mark>В</strong></p>'
                '<a href="/shop"><img src="/a.jpg"></a>'
                '<figure><a href="/b.jpg"><img src="/b.jpg"></a></figure>'
            ),
        )
        html = Markup(self.issue, ["#a", "#b"], "#toc").article(self.story)
        self.assertIn('<strong><span class="red">Б</span></strong><strong>В</strong>', html)
        self.assertIn('<a href="https://example.org/shop"><img', html)
        self.assertNotIn('href="https://example.org/b.jpg"', html)

    def test_notices_keep_source_separators(self):
        example = Example()
        example.pages[URL] = example.pages[URL].replace(
            b'<div id="atatags-x">',
            b'<hr><p>One</p><hr><figure><img src="/a.jpg"></figure><hr><div id="atatags-x">',
        )
        notices = collect(URL, example).articles[-1]
        self.assertEqual([b.kind for b in notices.blocks], ["p", "rule", "figure"])

    def test_incomplete_markup_rejected(self):
        with self.assertRaisesRegex(ValueError, "differs"):
            parse_article(Article(URL, "", "", "Test"), page("Unwrapped text<p>Wrapped text</p>"))

    def test_endnotes_require_a_rule_and_leading_numeric_markers(self):
        parse_article(
            self.story,
            page(
                "<p>Слово<sup>1</sup></p><hr><p><sup>1</sup> Первое.</p>"
                "<p><sup>2</sup> Второе.</p><p>Автор<sup>3</sup></p>"
                "<hr><p><sup>а</sup> Буква.</p>"
            ),
        )
        self.assertEqual([b.kind for b in self.story.blocks], ["p", "notes", "p", "rule", "p"])
        self.assertEqual(
            [b.text for b in self.story.blocks[1].children], ["", "1 Первое.", "2 Второе."]
        )

    def test_headline_protects_initials_and_short_ending(self):
        self.story.title = "Работы А. Иванова и Б. Петрова"
        html = Markup(self.issue, ["#a", "#b"], "#toc").article(self.story)
        self.assertIn('<span class="title-end">А.\xa0Иванова и\xa0Б.\xa0Петрова</span>', html)

    def test_offline_miss(self):
        with TemporaryDirectory() as dest, self.assertRaises(FileNotFoundError):
            Cache(dest, offline=True).get(URL)

    def test_verse_and_prose_whitespace(self):
        markup = Markup(self.issue, ["#a", "#b"], "#toc")
        self.assertEqual(
            markup.inline([Run("Стих\n\nВторая")], verse=True),
            "<p>Стих</p><p>&#160;</p><p>Вторая</p>",
        )
        self.assertEqual(prose("А. Иванов в 2020\xa0году"), "А.\xa0Иванов в\xa02020\xa0году")
        self.assertEqual(
            prose("преимущественно\xa0протестные\u202fощущения"),
            "преимущественно протестные ощущения",
        )

    def test_shared_links_and_escaping(self):
        markup = Markup(self.issue, ["#a", "#b"], "#toc")
        self.assertEqual(
            markup.inline([Run("А & Б", link=URL + "two")]), '<a href="#b">А &amp; Б</a>'
        )
        self.assertEqual(markup.inline([Run("К номеру", link=URL)]), '<a href="#toc">К номеру</a>')
        self.assertEqual(
            markup.inline([Run("x < y", italic=True, script="sup")]), "<sup><em>x &lt; y</em></sup>"
        )
