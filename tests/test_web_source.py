import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import unquote

import requests

from horisont_press.download import Cache
from horisont_press.web_source import CachedHTTPError, WebCache, issue_url

BASE = "https://astra-nova.org/issues/horisont/"
URL = BASE + "horisont-n-86/"


class SourceURLs(unittest.TestCase):
    def test_one_canonical_index(self):
        for url in (
            URL,
            URL.rstrip("/") + "?utm=123#contents",
            "  HTTPS://ASTRA-NOVA.ORG:443//issues///horisont/./HORISONT-N-86/// ",
            BASE + "horisont%2Dn-%38%36?url=https://other.org/",
        ):
            with self.subTest(url=url):
                self.assertEqual(issue_url(url), URL)

    def test_archive(self):
        self.assertEqual(issue_url(BASE + "n015"), BASE + "n015/")
        old = BASE + "горизонт-n-1060-2024/"
        self.assertEqual(unquote(issue_url(old)), old)
        self.assertEqual(issue_url(issue_url(old)), issue_url(old))

    def test_only_issue_indexes(self):
        for url in (
            URL.replace("https:", "http:"),
            URL.replace(".org", ".org.example"),
            URL.replace(".org", ".org@other.org"),
            URL.replace(".org", ".org:444"),
            URL.replace("astra", "user@astra"),
            URL.replace("/issues/", "/other/"),
            URL.replace("/issues/", "/iss\nues/"),
            BASE,
            BASE + "other/",
            BASE + "%2e%2e/horisont-n-86/",
            BASE + "horisont-n-%2538%2536/",
            URL + "story/",
            URL + "%2F..%2F",
            URL + "%ff",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                issue_url(url)


class SourceCache(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.cache = WebCache(self.directory)
        self.cache.session.get = Mock(return_value=Mock(content=b"page", status_code=200))

    @patch("horisont_press.download.time.sleep")
    @patch("horisont_press.download.time.monotonic", return_value=100)
    @patch("horisont_press.download.uniform", side_effect=[0, 0.1, 0.05])
    def test_persist_every_resource_and_throttle_only_misses(self, jitter, clock, sleep):
        image = "https://astra-nova.org/wp-content/uploads/A.jpg"
        urls = [URL, URL + "story/", image]
        self.cache.many([*urls, URL + "story//?ref=1", image + "?w=100"])
        self.assertEqual([c.args[0] for c in self.cache.session.get.call_args_list], urls)
        self.assertEqual(sleep.call_count, 2)
        self.assertAlmostEqual(sleep.call_args_list[0].args[0], 0.1)
        self.assertAlmostEqual(sleep.call_args_list[1].args[0], 0.2)
        self.assertEqual([c.args for c in jitter.call_args_list], [(0, 0.1)] * 3)
        offline = WebCache(self.directory, offline=True)
        self.assertEqual(offline.many(urls), dict.fromkeys(urls, b"page"))
        with self.assertRaises(FileNotFoundError):
            offline.get(image.lower())

    @patch("horisont_press.download.time.sleep")
    @patch("horisont_press.download.time.monotonic")
    @patch("horisont_press.download.uniform", return_value=0.1)
    def test_pause_starts_when_a_slow_request_finishes(self, jitter, clock, sleep):
        for cache in (Cache(self.directory), self.cache):
            with (
                self.subTest(cache=type(cache).__name__),
                patch.object(cache, "_session") as session,
            ):
                clock.side_effect = [10, 15, 15.04, 16, 17, 18]
                session.return_value.get.return_value = Mock(content=b"ok", status_code=200)
                url = URL + type(cache).__name__
                cache.get(url)
                cache.get(url)
                cache.get(url + "/next")
                cache.get(url + "/last")
                sleep.assert_called_once()
                self.assertAlmostEqual(sleep.call_args.args[0], 0.16)
                sleep.reset_mock()

    @patch("horisont_press.download.time.sleep")
    def test_resources_anywhere_on_the_same_origin(self, sleep):
        urls = [
            "https://astra-nova.org/",
            "https://astra-nova.org/media/Cover%201.jpg",
            "https://astra-nova.org/custom/Preview",
            URL + "Illustration.PNG",
            URL + "MixedCase/",
        ]
        self.cache.many(urls)
        self.assertEqual([c.args[0] for c in self.cache.session.get.call_args_list], urls)
        for url in urls:
            with self.assertRaises(ValueError):
                issue_url(url)

    def test_reject_unexpected_origins(self):
        for url in ("https://other.org/file", "http://astra-nova.org/other", URL + "../"):
            with self.assertRaises(ValueError):
                self.cache.get(url)
        self.cache.session.get.assert_not_called()

    @patch("horisont_press.download.time.sleep")
    def test_cached_errors_never_become_page_bodies(self, sleep):
        for status in (204, 301, 304, 400, 403, 404, 410, 451):
            with self.subTest(status=status):
                url = URL + str(status)
                self.cache.session.get.return_value = Mock(
                    status_code=status, headers={}, content=b"error page"
                )
                with self.assertRaisesRegex(CachedHTTPError, str(status)):
                    self.cache.get(url)
                for cache in (self.cache, WebCache(self.directory, offline=True)):
                    with self.assertRaisesRegex(CachedHTTPError, str(status)):
                        cache.get(url + "?ref=123")
                with self.assertRaises(FileNotFoundError):
                    Cache(self.directory, offline=True).get(url)
                self.cache.session.get.assert_called_once_with(
                    url, timeout=(12, 60), allow_redirects=False
                )
                self.cache.session.get.reset_mock()

    @patch("horisont_press.download.time.sleep")
    def test_non_200_expiry_across_restarts(self, sleep):
        for status in (200, 204, 206, 301, 304, 403, 404, 410, 425, 429, 500, 502, 503, 504):
            with self.subTest(status=status):
                ttl = 600 if status == 304 else 60
                url = URL + str(status)
                self.cache.session.get.return_value = Mock(
                    status_code=status,
                    headers={},
                    content=b"" if status == 200 else b"not a complete page",
                )
                with self.assertRaises(CachedHTTPError):
                    self.cache.get(url)
                record = self.cache._cache_path(url).with_suffix(".http")
                start = record.stat().st_mtime
                restarted = WebCache(self.directory)
                restarted.session.get = Mock(return_value=Mock(status_code=200, content=b"ok"))
                with patch("horisont_press.web_source.time.time", return_value=start + ttl - 1):
                    with self.assertRaises(CachedHTTPError):
                        restarted.get(url)
                    self.assertEqual(restarted.expires_at, start + ttl)
                    restarted.session.get.assert_not_called()
                with patch("horisont_press.web_source.time.time", return_value=start + ttl):
                    with self.assertRaises(FileNotFoundError):
                        WebCache(self.directory, offline=True).get(url)
                    self.assertEqual(restarted.get(url), b"ok")
                    self.assertFalse(record.exists())
                restarted.session.get.assert_called_once()

    @patch("horisont_press.download.time.sleep")
    def test_redirect_expires_independently_of_its_destination(self, sleep):
        get = self.cache.session.get
        get.side_effect = [
            Mock(status_code=301, headers={"Location": "target/"}),
            Mock(status_code=200, content=b"target"),
            Mock(status_code=200, content=b"new page"),
        ]
        self.assertEqual(self.cache.get(URL), b"target")
        start = self.cache._cache_path(URL).with_suffix(".http").stat().st_mtime
        with patch("horisont_press.web_source.time.time", return_value=start + 599):
            self.assertEqual(self.cache.get(URL), b"target")
        with patch("horisont_press.web_source.time.time", return_value=start + 600):
            self.assertEqual(self.cache.get(URL), b"new page")
            self.assertEqual(self.cache.get(URL + "target/"), b"target")
        self.assertEqual([c.args[0] for c in get.call_args_list], [URL, URL + "target/", URL])

    def test_cli_refreshes_hour_old_bodies_unless_offline(self):
        dest = self.cache._cache_path(URL)
        dest.write_bytes(b"old")
        expiry = dest.stat().st_mtime + 3600
        cache = Cache(self.directory)
        with patch.object(cache, "_session") as session:
            session.return_value.get.return_value = Mock(status_code=200, content=b"updated")
            with patch("horisont_press.download.time.time", return_value=expiry - 1):
                self.assertEqual(cache.get(URL), b"old")
            with patch("horisont_press.download.time.time", return_value=expiry):
                self.assertEqual(Cache(self.directory, offline=True).get(URL), b"old")
                self.assertEqual(self.cache._cache_path(URL).read_bytes(), b"old")
                self.assertEqual(cache.get(URL), b"updated")
            session.return_value.get.assert_called_once()

    def test_cli_does_not_persist_partial_responses_in_the_shared_cache(self):
        cache = Cache(self.directory)
        with patch.object(cache, "_session") as session:
            session.return_value.get.return_value = Mock(status_code=206, content=b"partial")
            cache.get(URL)
        with self.assertRaises(FileNotFoundError):
            WebCache(self.directory, offline=True).get(URL)

    def test_304_never_replaces_a_cached_body(self):
        def not_modified(*args, **kwargs):
            # A CLI download completes while the server waits for the response.
            self.cache._cache_path(URL).write_bytes(b"existing")
            return Mock(status_code=304, headers={}, content=b"")

        self.cache.session.get.side_effect = not_modified
        self.assertEqual(self.cache.get(URL), b"existing")
        self.assertEqual(WebCache(self.directory, offline=True).get(URL), b"existing")

    @patch("horisont_press.download.time.sleep")
    @patch("horisont_press.download.time.monotonic", return_value=100)
    @patch("horisont_press.download.uniform", return_value=0.1)
    def test_redirects_replay_offline_and_share_the_destination(self, jitter, clock, sleep):
        target = "https://astra-nova.org/Images/Cover.jpg"
        get = self.cache.session.get
        get.side_effect = [
            Mock(status_code=301, headers={"Location": "/Images/old"}),
            Mock(status_code=302, headers={"Location": "Cover.jpg?ref=2#top"}),
            Mock(status_code=200, content=b"cover"),
        ]
        self.assertEqual(self.cache.get(URL), b"cover")
        self.assertEqual(self.cache.get(target), b"cover")
        self.assertEqual(WebCache(self.directory, offline=True).get(URL), b"cover")
        self.assertEqual(
            [c.args[0] for c in get.call_args_list],
            [URL, "https://astra-nova.org/Images/old", target],
        )
        self.assertEqual(sleep.call_count, 2)
        self.assertTrue(all(c.kwargs["allow_redirects"] is False for c in get.call_args_list))

    @patch("horisont_press.download.time.sleep")
    def test_external_and_circular_redirects_are_cached_but_not_followed(self, sleep):
        locations = ("//other.org/file", "http://astra-nova.org/file", "?loop")
        for i, location in enumerate(locations):
            with self.subTest(location=location):
                get = self.cache.session.get
                get.return_value = Mock(status_code=307, headers={"Location": location})
                url = URL + str(i)
                for cache in (self.cache, WebCache(self.directory, offline=True)):
                    with self.assertRaises(CachedHTTPError):
                        cache.get(url)
                get.assert_called_once_with(url, timeout=(12, 60), allow_redirects=False)
                get.reset_mock()

    @patch("horisont_press.download.time.sleep")
    def test_network_failures_expire_after_a_minute(self, sleep):
        self.cache.session.get.side_effect = [
            requests.Timeout(),
            Mock(status_code=200, content=b"ok"),
        ]
        with self.assertRaises(CachedHTTPError):
            self.cache.get(URL)
        expiry = self.cache._cache_path(URL).with_suffix(".http").stat().st_mtime + 60
        with (
            patch("horisont_press.web_source.time.time", return_value=expiry - 1),
            self.assertRaises(CachedHTTPError),
        ):
            self.cache.get(URL)
        with patch("horisont_press.web_source.time.time", return_value=expiry):
            self.assertEqual(self.cache.get(URL), b"ok")

    @patch("horisont_press.download.time.sleep")
    def test_304_reuses_old_body_for_ten_minutes(self, sleep):
        get = self.cache.session.get
        get.side_effect = [
            Mock(status_code=200, content=b"old"),
            Mock(status_code=304),
            Mock(status_code=200, content=b"corrected"),
        ]
        self.assertEqual(self.cache.get(URL), b"old")
        dest = self.cache._cache_path(URL)
        start = dest.stat().st_mtime
        with patch("horisont_press.web_source.time.time", return_value=start + 3599):
            self.assertEqual(self.cache.get(URL), b"old")
            get.assert_called_once()
        with patch("horisont_press.web_source.time.time", return_value=start + 3600):
            self.assertEqual(self.cache.get(URL), b"old")
        self.assertEqual(get.call_count, 2)
        self.assertEqual(dest.stat().st_mtime, start)
        record = dest.with_suffix(".http")
        os.utime(record, (start + 3600, start + 3600))
        expiry = record.stat().st_mtime + 600
        with patch("horisont_press.web_source.time.time", return_value=expiry - 1):
            self.assertEqual(self.cache.get(URL), b"old")
        with patch("horisont_press.web_source.time.time", return_value=expiry):
            self.assertEqual(self.cache.get(URL), b"corrected")
        self.assertFalse(record.exists())

    @patch("horisont_press.download.time.sleep")
    def test_failure_expires_before_the_redirect(self, sleep):
        get = self.cache.session.get
        get.side_effect = [
            Mock(status_code=308, headers={"Location": URL + "new"}),
            Mock(status_code=503),
            Mock(status_code=200, content=b"ok"),
        ]
        with self.assertRaises(CachedHTTPError):
            self.cache.get(URL)
        with patch("horisont_press.web_source.time.time", return_value=self.cache.expires_at):
            self.assertEqual(self.cache.get(URL), b"ok")
        self.assertEqual([c.args[0] for c in get.call_args_list], [URL, URL + "new", URL + "new"])
