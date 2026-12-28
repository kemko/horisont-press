import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

from horizonter.__main__ import main
from horizonter.web import create_app
from horizonter.web_source import CachedHTTPError

URL = "https://astra-nova.org/issues/horisont/horisont-n-86/"


class Web(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = [Path(tmp.name) / f"horizont-86.{ext}" for ext in ("epub", "pdf")]
        for path in self.files:
            path.write_bytes(path.name.encode())
        self.build = Mock(return_value=self.files)
        self.app = create_app(self.build)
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

    def test_form_and_rejected_input(self):
        self.assertIn('name="url"', self.client.get("/").get_data(as_text=True))
        self.assertEqual(self.client.get("/?url=" + URL).status_code, 200)
        self.assertEqual(self.submit("https://example.org/").status_code, 400)
        self.assertEqual(self.submit(URL + "a" * 8192).status_code, 413)
        self.assertEqual(self.client.get("/issues/horisont-n-86").status_code, 404)
        self.build.assert_not_called()

    def test_share_one_active_build_and_serve_only_its_outputs(self):
        release = Event()
        self.addCleanup(release.set)

        def build(url):
            release.wait(5)
            return self.files

        self.build.side_effect = build
        response = self.submit(URL + "/?x=2#contents")
        self.assertEqual(response.status_code, 303)
        location = response.location
        self.assertEqual(self.submit().location, location)
        self.assertEqual(self.submit(URL.replace("86", "82")).status_code, 429)
        self.assertEqual(self.client.get(location).status_code, 202)
        self.assertEqual(self.client.get(location + "/pdf").status_code, 404)
        release.set()
        html = self.result(location)
        for path in self.files:
            link = location + "/" + path.suffix[1:]
            self.assertIn(link, html)
            with self.client.get(link) as download:
                self.assertEqual(download.data, path.read_bytes())
                self.assertIn("attachment", download.headers["Content-Disposition"])
        self.assertEqual(self.client.get(location + "/html").status_code, 404)
        self.assertEqual(self.submit(URL.rstrip("/")).location, location)
        self.build.assert_called_once_with(URL)

    @patch("horizonter.web.monotonic", return_value=100)
    def test_back_off_on_failures_and_allow_retry(self, clock):
        self.build.side_effect = [ValueError("private detail"), self.files]
        with self.assertLogs(self.app.logger, level="ERROR"):
            location = self.submit().location
            html = self.result(location)
        self.assertIn("Не удалось", html)
        self.assertNotIn("private detail", html)
        self.assertEqual(self.submit(URL.replace("86", "82")).status_code, 429)
        clock.return_value += 60
        self.assertEqual(self.submit(URL + "?retry=1").location, location)
        self.assertEqual(self.build.call_count, 1)
        clock.return_value += 300
        self.assertIn("Номер готов", self.result(self.submit().location))
        self.assertEqual(self.build.call_count, 2)

    @patch("horizonter.web.monotonic", return_value=100)
    @patch("horizonter.web_source.time.time", return_value=1000)
    def test_cached_error_retries_at_the_original_expiry(self, wall_clock, clock):
        self.build.side_effect = [CachedHTTPError("private detail", expires_at=1090), self.files]
        with self.assertLogs(self.app.logger, level="ERROR"):
            html = self.result(self.submit().location)
        self.assertIn("сохранён в кэше на 30 минут", html)
        self.assertNotIn("через пять минут", html)
        self.assertNotIn("private detail", html)
        clock.return_value += 89
        self.submit()
        self.assertEqual(self.build.call_count, 1)
        clock.return_value += 1
        self.assertIn("Номер готов", self.result(self.submit().location))

    def test_web_rejects_refresh_or_positional_url(self):
        for option in ("--refresh", URL):
            with (
                self.subTest(option=option),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit),
            ):
                main(["--web", option])

    @patch("waitress.serve")
    @patch("horizonter.__main__.build")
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
