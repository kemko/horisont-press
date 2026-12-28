"""Single-process web front end for the offline issue builder."""

from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from time import monotonic
from urllib.parse import unquote

from flask import Flask, abort, redirect, render_template, request, send_file, url_for

from .web_source import CachedHTTPError, issue_url


@dataclass(frozen=True)
class Job:
    url: str
    files: tuple[Path, ...] = ()
    retry_at: float = 0
    cached_error: bool = False


def create_app(build_issue):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 8192
    lock = Lock()
    jobs = {}
    active = None
    next_start = 0

    def run(slug, url):
        nonlocal active
        try:
            result = Job(url, tuple(build_issue(url)))
        except Exception as error:
            app.logger.exception("Failed to build %s", url)
            if isinstance(error, CachedHTTPError):
                result = Job(url, retry_at=monotonic() + error.retry_after, cached_error=True)
            else:
                result = Job(url, retry_at=monotonic() + 300)
        with lock:
            jobs[slug] = result
            active = None

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.post("/")
    def submit():
        nonlocal active, next_start
        try:
            url = issue_url(request.form.get("url", ""))
        except ValueError:
            return render_template(
                "index.html", error="Укажите ссылку на оглавление номера «Горизонта»."
            ), 400

        slug = unquote(url.rstrip("/").split("/")[-1])
        location = url_for("status", slug=slug)
        with lock:
            now = monotonic()
            job = jobs.get(slug)
            if active == slug or (job and job.files and all(p.is_file() for p in job.files)):
                return redirect(location, 303)
            if job and job.retry_at > now:
                return redirect(location, 303)
            if active or now < next_start:
                return render_template(
                    "index.html", error="Сервер занят. Попробуйте чуть позже."
                ), 429
            # One shared download budget. Never enqueue work behind an active build.
            active = slug
            next_start = now + 10
            jobs[slug] = Job(url)
            Thread(target=run, args=(slug, url), daemon=True).start()
        return redirect(location, 303)

    @app.get("/issues/<slug>")
    def status(slug):
        with lock:
            job = jobs.get(slug)
        if not job:
            abort(404)
        pending = not job.files and not job.retry_at
        return render_template(
            "index.html", job=job, slug=slug, pending=pending
        ), 202 if pending else 200

    @app.get("/issues/<slug>/<fmt>")
    def download(slug, fmt):
        with lock:
            job = jobs.get(slug)
        if job:
            for path in job.files:
                if path.suffix == "." + fmt and path.is_file():
                    return send_file(path, as_attachment=True)
        abort(404)

    return app
