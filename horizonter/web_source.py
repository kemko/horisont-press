"""Astra Nova URLs and the single worker's throttled download cache."""

import re
import time
from urllib.parse import quote, unquote, urlsplit

import requests

from .download import Cache

ORIGIN = "https://astra-nova.org"
PREFIX = "/issues/horisont/"
# Modern numbers, the early archive, and the two transitional WordPress slugs.
ISSUE = re.compile(r"horisont-n-[1-9][0-9]{0,3}|n[0-9]{3}|горизонт-n-(?:959|1060)-2024")


def _path(url):
    url = url.strip()
    if not url.isprintable():
        raise ValueError("Invalid URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in (
        "astra-nova.org",
        "astra-nova.org:443",
    ):
        raise ValueError("Expected an Astra Nova HTTPS URL")
    path = unquote(parts.path, errors="strict")
    segments = [s for s in path.split("/") if s not in ("", ".")]
    if ".." in segments or not path.isprintable() or any(c in path for c in "\\%?#"):
        raise ValueError("Invalid path")
    return "/" + "/".join(segments)


def issue_url(url):
    path = _path(url).lower()
    if not path.startswith(PREFIX) or not ISSUE.fullmatch(path[len(PREFIX) :]):
        raise ValueError("Expected a Горизонт issue index")
    return ORIGIN + quote(path).lower() + "/"


def resource_url(url):
    path = _path(url)
    if path.startswith("/wp-content/uploads/"):
        # Upload filenames are case sensitive. WordPress page slugs are lowercase.
        return ORIGIN + quote(path)
    path = path.lower()
    if not path.startswith(PREFIX) or not ISSUE.fullmatch(path[len(PREFIX) :].split("/")[0]):
        raise ValueError("Unexpected resource outside an issue")
    return ORIGIN + quote(path).lower() + "/"


class WebCache(Cache):
    """Used by one build at a time. Only misses consume the request budget."""

    def __init__(self, directory, *, offline=False):
        super().__init__(directory, offline=offline, workers=1)
        # No automatic retries, including on 429. The caller handles failed builds.
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Horizonter/1.0 (offline magazine reader)"})
        self.next_request = 0.0

    def get(self, url):
        return super().get(resource_url(url))

    def _fetch(self, url):
        if (delay := self.next_request - time.monotonic()) > 0:
            time.sleep(delay)
        self.next_request = time.monotonic() + 1
        response = self.session.get(url, timeout=(12, 60), allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise ValueError("Unexpected redirect")
        return response
