"""Single-process web front end for the offline issue builder."""

from dataclasses import dataclass
from pathlib import Path
from threading import Lock, Thread
from time import monotonic, time
from urllib.parse import unquote

from flask import Flask, Response, abort, redirect, render_template, request, send_file, url_for

from .web_source import ERROR_TTL, CachedHTTPError, issue_url


@dataclass(frozen=True)
class Job:
    url: str
    files: tuple[Path, ...] = ()
    expires_at: float = 0


def create_app(build_issue, cache):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 8192
    lock = Lock()
    jobs = {}
    active = None
    next_start = 0

    def run(slug, url):
        nonlocal active
        cache.begin_build()
        try:
            files = tuple(build_issue(url, cache=cache))
            result = Job(url, files, cache.expires_at)
        except CachedHTTPError as error:
            app.logger.warning("Failed to build %s: %s", url, error)
            result = Job(url, expires_at=cache.expires_at)
        except Exception:
            app.logger.exception("Failed to build %s", url)
            result = Job(url, expires_at=time() + ERROR_TTL)
        with lock:
            jobs[slug] = result
            active = None

    @app.after_request
    def prevent_indexing(response):
        response.headers["X-Robots-Tag"] = "noindex"
        return response

    @app.get("/robots.txt")
    def robots():
        return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")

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
            if active == slug or (
                job and job.expires_at > time() and all(p.is_file() for p in job.files)
            ):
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
        pending = not job.expires_at
        remaining = max(0, job.expires_at - time())
        return render_template(
            "index.html", job=job, slug=slug, pending=pending, remaining=remaining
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
