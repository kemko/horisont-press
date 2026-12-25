"""Command line interface for building an offline issue."""

import argparse
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml.etree import LxmlError
from requests import RequestException

from . import epub, pdf
from .core import collect
from .download import Cache

WRITERS = {"epub": epub.write, "pdf": pdf.write}


def build(url, cache, directory, formats, *, optimize_images=True):
    issue = collect(url, cache, optimize_images=optimize_images)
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
            WRITERS[fmt](issue, Path(stage) / dst.name)
            paths.append(dst)
        for dst in paths:
            (Path(stage) / dst.name).replace(dst)
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Collect a Horizont index and build offline reading files."
    )
    parser.add_argument("url", help="Issue contents URL")
    parser.add_argument(
        "-o", "--output", type=Path, default=Path("output"), help="Output root (default: output)"
    )
    parser.add_argument("--format", choices=["both", *WRITERS], default="both")
    parser.add_argument(
        "--cache", type=Path, default=Path(".cache"), help="Directory of cached HTTP responses"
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
    try:
        cache = Cache(args.cache, offline=args.offline, refresh=args.refresh)
        formats = WRITERS.keys() if args.format == "both" else [args.format]
        for path in build(
            args.url, cache, args.output, formats, optimize_images=not args.no_optimize_images
        ):
            print(path.resolve())
    except (ValueError, OSError, LxmlError, RequestException) as error:
        print(f"horizonter: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
