import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import unquote

from horizonter.web_source import WebCache, issue_url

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

    @patch("horizonter.web_source.time.sleep")
    @patch("horizonter.web_source.time.monotonic", return_value=100)
    def test_persist_every_resource_and_throttle_only_misses(self, clock, sleep):
        image = "https://astra-nova.org/wp-content/uploads/A.jpg"
        urls = [URL, URL + "story/", image]
        self.cache.many([*urls, URL + "story//?ref=1", image + "?w=100"])
        self.assertEqual([c.args[0] for c in self.cache.session.get.call_args_list], urls)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(1)
        offline = WebCache(self.directory, offline=True)
        self.assertEqual(offline.many(urls), dict.fromkeys(urls, b"page"))
        with self.assertRaises(FileNotFoundError):
            offline.get(image.lower())

    @patch("horizonter.web_source.time.sleep")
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

    def test_reject_unexpected_resources_and_redirects(self):
        for url in ("https://other.org/file", "http://astra-nova.org/other", URL + "../"):
            with self.assertRaises(ValueError):
                self.cache.get(url)
        self.cache.session.get.assert_not_called()
        self.cache.session.get.return_value.status_code = 302
        with self.assertRaises(ValueError):
            self.cache.many([URL, URL + "story/"])
        self.cache.session.get.assert_called_once_with(URL, timeout=(12, 60), allow_redirects=False)
        self.assertEqual(list(self.directory.iterdir()), [])
