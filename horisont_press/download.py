"""Cache public web resources by URL. Never use WP attachment IDs for identity."""

import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from random import uniform
from tempfile import NamedTemporaryFile
from threading import local
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

REQUEST_PAUSE = 0.1
BODY_TTL = 60 * 60


class Cache:
    def __init__(self, directory, *, offline=False, refresh=False, workers=1):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.refresh = refresh
        self.workers = workers
        self.next_request = 0.0
        self.local = local()

    def _session(self):
        if not hasattr(self.local, "session"):
            s = self.local.session = requests.Session()
            s.headers.update({"User-Agent": "horisont-press/1.0 (offline magazine reader)"})
            retries = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
            for protocol in ("https://", "http://"):
                s.mount(protocol, HTTPAdapter(max_retries=retries))
        return self.local.session

    def _fetch(self, url, *, allow_redirects=True):
        session = self._session()
        if self.workers > 1:
            # Explicit parallel mode is available to library callers.
            return session.get(url, timeout=(12, 60), allow_redirects=allow_redirects)
        if (delay := self.next_request - time.monotonic()) > 0:
            time.sleep(delay)
        try:
            return session.get(url, timeout=(12, 60), allow_redirects=allow_redirects)
        finally:
            self.next_request = time.monotonic() + REQUEST_PAUSE + uniform(0, REQUEST_PAUSE)

    def _cache_path(self, url):
        return self.directory / sha256(url.encode()).hexdigest()

    def _store(self, dest, content):
        with NamedTemporaryFile(dir=self.directory, delete=False) as f:
            f.write(content)
        Path(f.name).replace(dest)

    def _body_expiry(self, dest):
        if not dest.is_file():
            return 0
        return float("inf") if self.offline else dest.stat().st_mtime + BODY_TTL

    def get(self, url):
        if urlsplit(url).scheme not in ("http", "https"):
            raise ValueError(f"Unsupported URL: {url}")
        dest = self._cache_path(url)
        if not self.refresh and self._body_expiry(dest) > time.time():
            return dest.read_bytes()
        if self.offline:
            raise FileNotFoundError(f"Missing from offline cache: {url}")
        response = self._fetch(url)
        response.raise_for_status()
        if not response.content:
            raise ValueError(f"Empty response for {url}")
        if response.status_code == 200:
            self._store(dest, response.content)
        return response.content

    def many(self, urls, *, on_progress=None):
        urls = list(dict.fromkeys(urls))

        def read(results):
            files = {}
            if on_progress and urls:
                on_progress(0, len(urls))
            for url, data in zip(urls, results, strict=True):
                files[url] = data
                if on_progress:
                    on_progress(len(files), len(urls))
            return files

        if self.workers == 1:
            return read(map(self.get, urls))
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            return read(pool.map(self.get, urls))
