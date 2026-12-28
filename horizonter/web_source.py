"""Astra Nova URLs and the single worker's throttled download cache."""

import json
import re
import time
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

from .download import Cache

ORIGIN = "https://astra-nova.org"
PREFIX = "/issues/horisont/"
STATUS_TTL = 30 * 60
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

    def __init__(self, message, *, expires_at):
        super().__init__(message)
        self.retry_after = max(0, expires_at - time.time())


class WebCache(Cache):
    """Used by one build at a time. Only misses consume the request budget."""

    def __init__(self, directory, *, offline=False):
        super().__init__(directory, offline=offline, workers=1)
        # No automatic retries, including on 429. The caller handles failed builds.
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Horizonter/1.0 (offline magazine reader)"})
        self.next_request = 0.0

    def get(self, url):
        url = resource_url(url)
        visited = set()
        expires_at = float("inf")
        while url not in visited and len(visited) < 10:
            visited.add(url)
            result = self._lookup(url)
            if isinstance(result, bytes):
                return result
            status, location, expiry = result
            # A redirect may expire earlier than an error at its destination.
            expires_at = min(expires_at, expiry)
            if status not in (301, 302, 303, 307, 308) or not location:
                raise CachedHTTPError(
                    f"HTTP {status} without usable content for {url}", expires_at=expires_at
                )
            try:
                url = resource_url(urljoin(url, location))
            except ValueError as exc:
                raise CachedHTTPError(f"Invalid redirect for {url}", expires_at=expires_at) from exc
        raise CachedHTTPError(
            f"Redirect loop or too many redirects for {url}", expires_at=expires_at
        )

    def _lookup(self, url: str) -> bytes | tuple[int, str | None, float]:
        dest = self._cache_path(url)
        if dest.is_file():
            return dest.read_bytes()

        # Keep status records separate from raw CLI bodies. A redirect is
        # reusable even if its destination temporarily fails.
        record = dest.with_suffix(".http")
        if record.is_file():
            expires_at = record.stat().st_mtime + STATUS_TTL
            if time.time() < expires_at:
                status, location = json.loads(record.read_bytes())
                return status, location, expires_at
            if not self.offline:
                record.unlink(missing_ok=True)
        if self.offline:
            raise FileNotFoundError(f"Missing from offline cache: {url}")

        response = self._fetch(url)
        status = response.status_code
        if status == 200:
            if not response.content:
                raise ValueError(f"Empty response for {url}")
            self._store(dest, response.content)
            return response.content
        if status >= 500 or status in (408, 425, 429) or "Retry-After" in response.headers:
            raise requests.HTTPError(f"HTTP {status} for {url}", response=response)
        # A 304 never replaces a body written while this request was in flight.
        if status == 304 and dest.is_file():
            return dest.read_bytes()
        location = response.headers.get("Location")
        self._store(record, json.dumps([status, location]).encode())
        return status, location, record.stat().st_mtime + STATUS_TTL

    def _fetch(self, url):
        if (delay := self.next_request - time.monotonic()) > 0:
            time.sleep(delay)
        self.next_request = time.monotonic() + 1
        return self.session.get(url, timeout=(12, 60), allow_redirects=False)
