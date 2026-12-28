import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import ANY, Mock, patch

from lxml import html

from horisont_press.__main__ import main
from horisont_press.web import create_app
from horisont_press.web_source import WebCache

URL = "https://astra-nova.org/issues/horisont/horisont-n-86/"


class Web(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = [Path(tmp.name) / f"horizont-86.{ext}" for ext in ("epub", "pdf")]
        for path in self.files:
            path.write_bytes(path.name.encode())
        self.build = Mock(return_value=self.files)
        self.cache = WebCache(Path(tmp.name) / "cache")
        self.app = create_app(self.build, self.cache)
        self.client = self.app.test_client()

    def submit(self, url=URL):
        return self.client.post("/", data={"url": url})

    def result(self, location):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            response = self.client.get(location)
            if response.status_code != 202:
                self.assertEqual(response.status_code, 200)
                return response.get_data(as_text=True)
            sleep(0.01)
        self.fail("Build did not finish")

    def test_pages_request_no_indexing(self):
        for response in (self.client.get("/"), self.submit("invalid")):
            self.assertEqual(response.headers["X-Robots-Tag"], "noindex")
            page = html.fromstring(response.data)
            self.assertEqual(page.xpath('/html/head/meta[@name="robots"]/@content'), ["noindex"])

    def test_robots_txt_disallows_all_crawling(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertEqual(response.get_data(as_text=True), "User-agent: *\nDisallow: /\n")

    def test_form_and_rejected_input(self):
        self.assertIn('name="url"', self.client.get("/").get_data(as_text=True))
        self.assertEqual(self.client.get("/?url=" + URL).status_code, 200)
        self.assertEqual(self.submit("https://example.org/").status_code, 400)
        self.assertEqual(self.submit(URL + "a" * 8192).status_code, 413)
        self.assertEqual(self.client.get("/issues/horisont-n-86").status_code, 404)
        self.build.assert_not_called()

    def test_results_require_a_submission_in_each_browser(self):
        other = self.app.test_client()
        submitted = self.submit()
        location = submitted.location
        self.assertIn("Номер готов", self.result(location))
        home = other.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertIn('name="url"', home.get_data(as_text=True))
        self.assertNotIn("Номер готов", home.get_data(as_text=True))

        unavailable = other.get(location)
        self.assertEqual(unavailable.status_code, 404)
        page = html.fromstring(unavailable.data)
        self.assertEqual(page.xpath("//form/@action"), ["/"])
        self.assertFalse(page.xpath('//a[@class="download"]'))
        for path in (location + "/pdf", location + "/epub"):
            with other.get(path) as response:
                self.assertEqual(response.status_code, 404)
        accepted = other.post(page.forms[0].action, data={"url": URL}, follow_redirects=True)
        self.assertIn("Номер готов", accepted.get_data(as_text=True))

        home = self.client.get("/")
        self.assertIn('name="url"', home.get_data(as_text=True))
        self.assertEqual(self.client.get(location).status_code, 404)
        self.assertEqual(self.client.get(location + "/pdf").status_code, 404)
        self.assertIn("Номер готов", other.get(location).get_data(as_text=True))
        with other.get(location + "/pdf") as download:
            self.assertEqual(download.data, self.files[1].read_bytes())
        self.assertIn("Номер готов", self.result(self.submit().location))
        self.build.assert_called_once()

    def test_browser_responses_cannot_be_cached(self):
        home = self.client.get("/")
        submitted = self.submit()
        location = submitted.location
        self.result(location)
        with self.client.get(location + "/epub") as download:
            for response in (home, submitted, self.client.get(location), download):
                self.assertTrue(response.cache_control.private)
                self.assertTrue(response.cache_control.no_store)

    @patch("horisont_press.progress.monotonic", return_value=100)
    def test_status_tracks_items_between_log_entries_and_freezes_on_completion(self, clock):
        updated = Event()
        release = Event()
        self.addCleanup(release.set)

        def build(url, cache, progress):
            for n in range(36):
                clock.return_value = 100 + n
                progress.report("Загружаем изображения", done=n, total=100)
            updated.set()
            release.wait(5)
            progress.report("Верстаем PDF")
            progress.finish()
            return self.files

        self.build.side_effect = build
        with redirect_stderr(StringIO()) as log:
            location = self.submit().location
            self.assertTrue(updated.wait(5))
            response = self.client.get(location)
            self.assertEqual(response.status_code, 202)
            page = html.fromstring(response.data)
            self.assertIn("Загружаем изображения · 35 из 100", page.text_content())
            self.assertIn("Прошло 35 с", page.text_content())
            self.assertTrue(page.xpath('//progress[@value="35" and @max="100"]'))
            self.assertTrue(page.xpath('//meta[@http-equiv="refresh" and @content="5"]'))
            self.assertEqual(self.submit().location, location)
            release.set()
            self.assertIn("Время сборки — 35 с", self.result(location))
        self.assertEqual(
            log.getvalue().splitlines(),
            [
                "[0 с] Загружаем изображения · 0 из 100",
                "[15 с] Загружаем изображения · 15 из 100",
                "[30 с] Загружаем изображения · 30 из 100",
                "[35 с] Верстаем PDF",
                "[35 с] Номер готов",
            ],
        )
        clock.return_value += 10
        ready = self.result(location)
        self.assertIn("Время сборки — 35 с", ready)
        self.assertNotIn("<progress", ready)
        self.build.assert_called_once()

    def test_share_one_active_build_and_serve_only_its_outputs(self):
        release = Event()
        self.addCleanup(release.set)

        def build(url, cache, progress):
            release.wait(5)
            return self.files

        self.build.side_effect = build
        response = self.submit(URL + "/?x=2#contents")
        self.assertEqual(response.status_code, 303)
        location = response.location
        self.assertEqual(self.submit().location, location)
        self.assertEqual(self.submit(URL.replace("86", "82")).status_code, 429)
        self.assertEqual(self.client.get(location).status_code, 202)
        other = self.app.test_client()
        self.assertEqual(other.get(location).status_code, 404)
        self.assertEqual(other.post("/", data={"url": URL}, follow_redirects=True).status_code, 202)
        self.assertEqual(self.client.get(location + "/pdf").status_code, 404)
        release.set()
        html = self.result(location)
        self.assertIn("Номер готов", other.get(location).get_data(as_text=True))
        for path in self.files:
            link = location + "/" + path.suffix[1:]
            self.assertIn(link, html)
            with self.client.get(link) as download:
                self.assertEqual(download.data, path.read_bytes())
                self.assertEqual(download.headers["X-Robots-Tag"], "noindex")
                self.assertIn("attachment", download.headers["Content-Disposition"])
        self.assertEqual(self.client.get(location + "/html").status_code, 404)
        self.assertEqual(self.submit(URL.rstrip("/")).location, location)
        self.build.assert_called_once_with(URL, cache=self.cache, progress=ANY)

    @patch("horisont_press.web.monotonic", return_value=100)
    @patch("horisont_press.web.time", return_value=1000)
    def test_back_off_on_failures_and_allow_retry(self, wall_clock, clock):
        self.build.side_effect = [ValueError("private detail"), self.files]
        with self.assertLogs(self.app.logger, level="ERROR"):
            location = self.submit().location
            html = self.result(location)
        self.assertIn("Не удалось", html)
        self.assertNotIn("private detail", html)
        self.assertEqual(self.submit(URL.replace("86", "82")).status_code, 429)
        clock.return_value += 59
        wall_clock.return_value += 59
        self.assertEqual(self.submit(URL + "?retry=1").location, location)
        self.assertEqual(self.build.call_count, 1)
        clock.return_value += 1
        wall_clock.return_value += 1
        self.assertIn("Номер готов", self.result(self.submit().location))
        self.assertEqual(self.build.call_count, 2)

    @patch("horisont_press.web.monotonic", return_value=100)
    def test_cached_error_retries_at_the_original_expiry(self, clock):
        def build(url, cache, progress):
            cache.get(url)
            return self.files

        self.cache.session.get = Mock(
            side_effect=[Mock(status_code=404), Mock(status_code=200, content=b"published")]
        )
        self.build.side_effect = build
        with self.assertLogs(self.app.logger, level="WARNING"):
            html = self.result(self.submit().location)
        self.assertIn("Повторить попытку", html)
        expiry = self.cache.expires_at
        clock.return_value += 59
        with patch("horisont_press.web.time", return_value=expiry - 1):
            self.submit()
            self.assertEqual(self.build.call_count, 1)
        with (
            patch("horisont_press.web.time", return_value=expiry),
            patch("horisont_press.web_source.time.time", return_value=expiry),
        ):
            self.assertIn("Номер готов", self.result(self.submit().location))
        self.assertEqual(self.cache.session.get.call_count, 2)

    @patch("horisont_press.web.monotonic", return_value=100)
    def test_ready_files_expire_with_the_oldest_input(self, clock):
        def build(url, cache, progress):
            self.files[0].write_bytes(cache.get(url + "story/"))
            return self.files

        self.build.side_effect = build
        story = self.cache._cache_path(URL + "story/")
        story.write_bytes(b"first edition")
        self.cache.session.get = Mock(return_value=Mock(status_code=200, content=b"corrected"))
        expiry = story.stat().st_mtime + 3600
        other = self.app.test_client()
        with (
            patch("horisont_press.web.time", return_value=expiry - 20),
            patch("horisont_press.web_source.time.time", return_value=expiry - 20),
        ):
            location = self.submit().location
            self.result(location)
            self.assertEqual(self.files[0].read_bytes(), b"first edition")
            self.assertEqual(other.post("/", data={"url": URL}).location, location)
            self.assertEqual(other.get(location).status_code, 200)
            self.assertEqual(self.build.call_count, 1)
        clock.return_value += 20
        with (
            patch("horisont_press.web.time", return_value=expiry),
            patch("horisont_press.web_source.time.time", return_value=expiry),
        ):
            self.result(location)
            self.cache.session.get.assert_not_called()
            self.result(self.submit().location)
            self.assertEqual(other.get(location).status_code, 404)
            self.assertEqual(other.get(location + "/epub").status_code, 404)
        self.assertEqual(self.files[0].read_bytes(), b"corrected")
        self.assertEqual(self.build.call_count, 2)

    def test_web_rejects_refresh_or_positional_url(self):
        for option in ("--refresh", URL):
            with (
                self.subTest(option=option),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                main(["--web", option])

    @patch("waitress.serve")
    @patch("horisont_press.__main__.build")
    def test_server_options(self, build, serve):
        with TemporaryDirectory() as tmp:
            build.return_value = self.files
            self.assertEqual(main(["--web", "--offline", "--cache", tmp, "--port", "8081"]), 0)
            self.assertEqual(serve.call_args.kwargs["host"], "127.0.0.1")
            self.assertEqual(serve.call_args.kwargs["port"], 8081)
            self.client = serve.call_args.args[0].test_client()
            self.result(self.submit().location)
            cache = build.call_args.kwargs["cache"]
            self.assertTrue(cache.offline)
            self.assertEqual(cache.directory, Path(tmp))
            self.assertFalse(cache.refresh)
