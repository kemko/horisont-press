"""Single-process web front end for the offline issue builder."""

from dataclasses import dataclass, field, replace
from pathlib import Path
from secrets import token_bytes
from threading import Lock, Thread
from time import monotonic, time
from urllib.parse import unquote

from flask import (
    Flask,
    Response,
    abort,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from .progress import Progress
from .web_source import ERROR_TTL, CachedHTTPError, issue_url


@dataclass(frozen=True)
class Job:
    url: str
    generation: int
    progress: Progress = field(default_factory=Progress)
    files: tuple[Path, ...] = ()
    expires_at: float = 0

    def reusable(self):
        return self.expires_at > time() and all(path.is_file() for path in self.files)


def create_app(build_issue, cache):
    app = Flask(__name__, static_folder=None)
    # The signing key and the in-memory jobs have the same lifetime.
    app.config.update(
        MAX_CONTENT_LENGTH=8192,
        SECRET_KEY=token_bytes(32),
        SESSION_COOKIE_NAME="horisont_session",
        SESSION_COOKIE_SAMESITE="Lax",
    )
    lock = Lock()
    jobs = {}
    active = None
    next_start = 0

    def run(slug, job):
        nonlocal active
        cache.begin_build()
        try:
            files = tuple(build_issue(job.url, cache=cache, progress=job.progress))
            result = replace(job, files=files, expires_at=cache.expires_at)
        except CachedHTTPError as error:
            app.logger.warning("Failed to build %s: %s", job.url, error)
            result = replace(job, expires_at=cache.expires_at)
        except Exception:
            app.logger.exception("Failed to build %s", job.url)
            result = replace(job, expires_at=time() + ERROR_TTL)
        with lock:
            jobs[slug] = result
            active = None

    @app.after_request
    def response_headers(response):
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/robots.txt")
    def robots():
        return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")

    @app.get("/")
    def index():
        session.pop("job", None)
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
        with lock:
            now = monotonic()
            job = jobs.get(slug)
            if not job or (active != slug and not job.reusable()):
                if active or now < next_start:
                    return render_template(
                        "index.html", error="Сервер занят. Попробуйте чуть позже."
                    ), 429
                # One shared download budget. Never enqueue work behind an active build.
                active = slug
                next_start = now + 10
                job = Job(url, generation=job.generation + 1 if job else 1)
                jobs[slug] = job
                Thread(target=run, args=(slug, job), daemon=True).start()
            session["job"] = (slug, job.generation)
        return redirect(url_for("status", slug=slug), 303)

    def submitted_job(slug):
        with lock:
            job = jobs.get(slug)
        if job and session.get("job") == (slug, job.generation):
            return job
        return None

    @app.get("/issues/<slug>")
    def status(slug):
        job = submitted_job(slug)
        if not job:
            return render_template(
                "index.html", error="Сборка недоступна в этой сессии. Укажите ссылку на номер."
            ), 404
        pending = not job.expires_at
        remaining = max(0, job.expires_at - time())
        return render_template(
            "index.html", job=job, slug=slug, pending=pending, remaining=remaining
        ), 202 if pending else 200

    @app.get("/issues/<slug>/<fmt>")
    def download(slug, fmt):
        job = submitted_job(slug)
        if not job:
            abort(404)
        for path in job.files:
            if path.suffix == "." + fmt and path.is_file():
                return send_file(path, as_attachment=True)
        abort(404)

    return app
