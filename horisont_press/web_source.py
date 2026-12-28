"""Astra Nova URLs and the single worker's throttled download cache."""

import json
import re
import time
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

from .download import BODY_TTL, Cache

ORIGIN = "https://astra-nova.org"
PREFIX = "/issues/horisont/"
REDIRECTS = {301, 302, 303, 307, 308}
METADATA_TTL = 10 * 60
ERROR_TTL = 60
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
    if ".." in segments or not path.isprintable() or "\\" in path:
        raise ValueError("Invalid path")
    suffix = "/" if segments and path.endswith("/") else ""
    return "/" + "/".join(segments) + suffix


def issue_url(url):
    path = _path(url).rstrip("/").lower()
    if not path.startswith(PREFIX) or not ISSUE.fullmatch(path[len(PREFIX) :]):
        raise ValueError("Expected a Горизонт issue index")
    return ORIGIN + quote(path).lower() + "/"


def resource_url(url):
    # Keep arbitrary filenames and trailing slashes intact. WordPress uses
    # lowercase percent escapes in article URLs in the existing CLI cache.
    path = quote(_path(url), safe="/:@!$&'()*+,;=")
    return ORIGIN + re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), path)


class CachedHTTPError(requests.HTTPError):
    """A stored response cannot provide the requested resource."""


def status_ttl(status, location):
    if status == 304 or (status in REDIRECTS and location):
        return METADATA_TTL
    return ERROR_TTL


class WebCache(Cache):
    """Used by one build at a time. Only misses consume the request budget."""

    def __init__(self, directory, *, offline=False):
        super().__init__(directory, offline=offline, workers=1)
        # No automatic retries, including on 429. The caller handles failed builds.
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "horisont-press/1.0 (offline magazine reader)"})
        self.begin_build()

    def begin_build(self):
        # Reuse a finished edition only while all of its inputs are fresh.
        self.expires_at = float("inf") if self.offline else time.time() + BODY_TTL

    def _session(self):
        return self.session

    def get(self, url):
        url = resource_url(url)
        visited = set()
        while url not in visited and len(visited) < 10:
            visited.add(url)
            dest = self._cache_path(url)
            result, expiry = self._lookup(url, dest)
            self.expires_at = min(self.expires_at, expiry)
            if isinstance(result, bytes):
                return result
            status, location = result
            if status == 304 and dest.is_file():
                return dest.read_bytes()
            if status not in REDIRECTS or not location:
                reason = f"HTTP {status}" if status else "Network error"
                raise CachedHTTPError(f"{reason} without usable content for {url}")
            try:
                url = resource_url(urljoin(url, location))
            except ValueError as exc:
                raise CachedHTTPError(f"Invalid redirect for {url}") from exc
        raise CachedHTTPError(f"Redirect loop or too many redirects for {url}")

    def _lookup(self, url, dest) -> tuple[bytes | tuple[int, str | None], float]:
        expiry = self._body_expiry(dest)
        if time.time() < expiry:
            return dest.read_bytes(), expiry

        # Retain stale bodies for offline builds and 304 responses. Keep their
        # timestamps unchanged so a 304 renews them for only ten minutes.
        record = dest.with_suffix(".http")
        if record.is_file():
            status, location = json.loads(record.read_bytes())
            expiry = record.stat().st_mtime + status_ttl(status, location)
            if time.time() < expiry:
                return (status, location), expiry
        if self.offline:
            raise FileNotFoundError(f"Missing from offline cache: {url}")

        try:
            response = self._fetch(url, allow_redirects=False)
        except requests.RequestException:
            # A transport failure has no HTTP status. Never persist exception details.
            status, location = 0, None
        else:
            status = response.status_code
            if status == 200 and response.content:
                self._store(dest, response.content)
                record.unlink(missing_ok=True)
                return response.content, self._body_expiry(dest)
            location = response.headers.get("Location") if status in REDIRECTS else None

        self._store(record, json.dumps([status, location]).encode())
        expiry = record.stat().st_mtime + status_ttl(status, location)
        return (status, location), expiry
