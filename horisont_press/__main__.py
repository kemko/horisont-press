"""Command line interface for building an offline issue."""

import argparse
import sys
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml.etree import LxmlError
from requests import RequestException

from . import epub, pdf
from .core import collect
from .download import Cache
from .progress import Progress

WRITERS = {"epub": epub.write, "pdf": pdf.write}


def build(url, cache, directory, formats, *, optimize_images=True, progress=None):
    progress = progress or Progress()
    issue = collect(url, cache, optimize_images=optimize_images, report=progress.report)
    print(
        f"{issue.title} · {sum(not a.back_matter for a in issue.articles)} articles · "
        f"{len(issue.assets)} unique images",
        flush=True,
    )
    base = "horizont-" + issue.number.split("(")[-1].rstrip(")")
    directory.mkdir(parents=True, exist_ok=True)
    # If validation or pagination fails, keep the last complete edition.
    paths = []
    with TemporaryDirectory(dir=directory) as stage:
        for fmt in formats:
            dst = directory / fmt / f"{base}.{fmt}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            WRITERS[fmt](issue, Path(stage) / dst.name, report=progress.report)
            paths.append(dst)
        for dst in paths:
            (Path(stage) / dst.name).replace(dst)
    progress.finish()
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Collect a Horizont index and build offline reading files."
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("url", nargs="?", help="Issue contents URL")
    source.add_argument("--web", action="store_true", help="Serve the issue submission form")
    parser.add_argument("--host", default="127.0.0.1", help="Web bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Web port (default: 8080)")
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("output"), help="Output root (default: output)"
    )
    parser.add_argument("--format", choices=["both", *WRITERS], default="both")
    parser.add_argument(
        "--cache", type=Path, help="HTTP cache directory (default: .cache, or tmp for --web)"
    )
    parser.add_argument(
        "--no-optimize-images",
        action="store_true",
        help="Keep original JPEG and PNG files, including embedded previews",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Use cached responses only")
    mode.add_argument(
        "--refresh", action="store_true", help="Download fresh copies of all pages and images"
    )
    args = parser.parse_args(argv)
    if args.web and args.refresh:
        parser.error("--refresh is unavailable in web mode")
    if args.web and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    formats = tuple(WRITERS) if args.format == "both" else [args.format]
    optimize = not args.no_optimize_images
    try:
        if args.web:
            from waitress import serve

            from .web import create_app
            from .web_source import WebCache

            cache = WebCache(args.cache or Path("tmp"), offline=args.offline)
            build_issue = partial(
                build,
                directory=args.output.resolve(),
                formats=formats,
                optimize_images=optimize,
            )
            serve(
                create_app(build_issue, cache),
                host=args.host,
                port=args.port,
                max_request_body_size=8192,
            )
            return 0
        cache = Cache(args.cache or Path(".cache"), offline=args.offline, refresh=args.refresh)
        for path in build(args.url, cache, args.output, formats, optimize_images=optimize):
            print(path.resolve())
    except (ValueError, OSError, LxmlError, RequestException) as error:
        print(f"horisont-press: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
