# Horisont Press

Turn a public [Горизонт issue index](https://astra-nova.org/issues/horisont/horisont-n-86/) into a reflowable EPUB 3 and a two-column A4 PDF. The issue contents determine article order, section titles, author credits, punctuation and summaries. Both editions include the original cover, cover credit, illustrations, book listings and notices at the foot of the index.

## Run

Use Python 3.10 or later. For PDF export install Pango and the native libraries listed in the [WeasyPrint installation guide](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation). On macOS with Homebrew run `brew install pango`. If you only need EPUB, `--format epub` skips loading the PDF engine.

From the project directory, create an environment and install the package once.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m horisont_press https://astra-nova.org/issues/horisont/horisont-n-86/
```

The example writes `output/epub/horizont-86.epub` and `output/pdf/horizont-86.pdf`. The installed `horisont-press` command takes the same arguments. For development install with `pip install -e '.[check]'` inside the environment.

| Option | Effect |
| --- | --- |
| `--format epub` or `--format pdf` | Build one edition. The default builds both. |
| `-o DIRECTORY` | Change the root containing the two output directories. |
| `--cache DIRECTORY` | Choose a cache directory. Online builds reuse downloaded files for one hour. The CLI defaults to `.cache` in the current directory. |
| `--offline` | Use only cached pages and images, even if older than one hour. A missing resource stops the build. |
| `--refresh` | Fetch all resources again after an editorial update. |
| `--no-optimize-images` | Skip optional image optimization and retain embedded previews. |

The command stages all requested outputs before replacing existing files. Use `--refresh` if a cached response is stale or malformed. External references, purchase links and videos remain clickable web links. The editions can be read without fetching any assets.

## Web server

Run `.venv/bin/python -m horisont_press --web --cache tmp` and open
[127.0.0.1:8080](http://127.0.0.1:8080/). Paste an issue index such as
`https://astra-nova.org/issues/horisont/horisont-n-86/`. The status page refreshes
every five seconds and offers downloads when the build finishes. Use `--host` and
`--port` to change the listening address. The form has no authentication.

The status page shows the current step and elapsed time. Downloads and image
processing show completed items and totals. PDF layout shows the current task
because the number of passes varies by issue. The finished page shows the total
build time. Both the CLI and web server log each new stage to standard error.
Within a stage, progress updates are logged at most once every 15 seconds.

The home page always shows the form and clears the current selection in that
browser session. A signed session cookie grants access to the status and files
of the most recent submission. Tabs in the same session share this selection.
After returning to the form or opening a private window, submit the issue again.
The server reuses the running build or cached edition. Responses use
`Cache-Control: private, no-store` so browsers and proxies do not cache them.

- All responses, including PDF and EPUB downloads, carry `X-Robots-Tag: noindex`.
  The form and status pages also include a `noindex` robots meta tag.
  `/robots.txt` disallows crawling the entire site. Crawlers that respect this
  rule may never see `noindex`, so known URLs can still appear in search results.
- Only HTTPS issue indexes under `astra-nova.org/issues/horisont/` are accepted,
  including the older `n015` style and the Cyrillic slugs for issues 59 and 60.
  Queries and fragments are dropped. Repeated slashes, case, percent escapes and
  trailing slashes normalize to a single key. Article links cannot start a build.
- In web mode `--cache` defaults to `tmp/` in the working directory. All downloaded
  HTML and images stay on disk across restarts. Use `--offline --cache .cache` to
  reuse the CLI cache without making network requests. Web mode rejects `--refresh`.
- Linked resources and redirect targets may use any path on the same HTTPS
  origin. The server downloads one resource at a time and never retries automatically.
  After each download it picks a random pause of 100–200 ms. Cache hits skip the wait.
- Run one server process. One build runs at a time, with at least ten seconds
  between starts. Repeated submissions share a running build. Other submissions
  receive HTTP 429 while busy.

The web server caches each URL independently. Reading an entry or restarting
the server does not reset its age.

| Response | Reuse period |
| --- | --- |
| 200 with a nonempty body | 1 hour |
| 301, 302, 303, 307 or 308 with a destination, and 304 | 10 minutes |
| Other responses (including 4xx, 5xx, empty 200 and partial 206), timeouts and network failures | 1 minute |

A 304 reuses the previous body if available. Without a body, the build fails
until the status expires. The original file stays available for offline use.
Each redirect hop has its own expiry and counts toward the download rate limit.

A completed edition is reused until its first input expires. Submitting the
issue again then rebuilds it, fetching only expired or missing resources.
Opening the status page or downloading the last edition never starts a build.

## Docker

For the web server, run `docker compose up --build -d` from the repository root.
Open [127.0.0.1:8080](http://127.0.0.1:8080/) on the host. Compose publishes the
port on loopback only. The named `data` volume keeps the source cache in `/data/tmp`
and editions in `/data/output` across container replacements. Stop the server with
`docker compose down` to retain the volume.

After a successful push build on `master`, pull `ghcr.io/kemko/horisont-press:latest` with
`docker pull ghcr.io/kemko/horisont-press:latest`. Use that image name in place of `horisont-press`
in the run command below. Private packages require a Docker login to `ghcr.io`.

Build the image locally and mount a writable directory for both the cache and the editions.

```sh
docker build -t horisont-press .
mkdir -p data
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD/data:/data" horisont-press \
  https://astra-nova.org/issues/horisont/horisont-n-86/
```

The image includes Pango, the bundled fonts and `jpegtran`. It accepts the same arguments as
the CLI and writes to `data/.cache` and `data/output` on the host.

## Image quality

Both formats use lossless image optimization by default. The cache always retains the original downloads. The shared image processor removes redundant EXIF and Photoshop JPEG thumbnails, preserves credits and ICC profiles, and recompresses PNGs. A smaller encoding is accepted only if the decoded pixels, dimensions and color information match the input. This also applies to the cover. No resizing or JPEG quality setting is involved.

When available, `jpegtran` from libjpeg-turbo optimizes JPEG coding without requantizing the image. Horisont Press looks on PATH and in the usual Homebrew directories. Preview removal and PNG optimization also work without this tool. The PDF embeds the same optimized JPEG streams as the EPUB. The image pipeline corrects EXIF orientation once. Keep `image-orientation: none` in the print stylesheet to prevent a second JPEG encoding pass.

Use `--no-optimize-images` to pass compatible JPEGs and PNGs to the exporters unchanged. PDF stores PNG pixel data in its own stream format. Orientation correction and conversion of unsupported formats still apply. In Python, pass `optimize_images=False` to `collect` for the same behavior.

## Implementation

- `download.py` retrieves HTML and images sequentially by default, with a random 100–200 ms pause between downloads, timeouts and persistent caching. The CLI also retries transient failures. Python callers can opt into parallel downloads with `Cache(directory, workers=4)` to skip the pause.
- `core.py` reads the WordPress article body and contents headings. It removes site controls and scripts, follows the issue’s child links, and compares the collected text and image sequence against the source. It prefers displayed image paths because WordPress attachment metadata can point to older covers.
- `images.py` prepares the shared assets and verifies each candidate against the decoded source.
- `model.py` defines the shared issue, articles, blocks, styled runs and images. Use `collect(url, Cache(directory))` from `horisont_press.core` with `Cache` from `horisont_press.download`. Both exporters accept `write(issue, path)`.
- `markup.py` turns the issue model into shared XHTML for contents, titles, text, figures, tables and book listings. It maps internal hyperlinks to the destinations supplied by each exporter. It also normalizes nonbreaking spaces in prose while retaining explicit verse lines.
- `epub.py` packages the shared fragments into individual chapters with a navigation document, fonts and artwork. The reading device controls reflow using `epub.css`.
- `pdf.py` assembles one HTML document with the cover, masthead, contents and articles. WeasyPrint reads only local resources. `print.css` controls A4 page margins, running headers, the link back to the contents, and the two-column flow. Each article begins on a new page. The contents use CSS `target-counter` for page numbers, including when the contents run to multiple pages.
- `fonts.css` declares the typefaces used by both editions. To change the print design, edit `print.css`. To change how a source structure is interpreted, edit `core.py` and its parser tests.

Both editions use a small Noto Sans SC subset for characters missing from PT Serif and PT Sans.
If WeasyPrint reports a `.notdef` glyph, check the printed page. System fonts can hide a
missing character on a development machine. To extend the subset, download
[`NotoSansSC[wght].ttf`](https://github.com/google/fonts/tree/main/ofl/notosanssc) as
`NotoSansSC.ttf`, append the new characters to the text below and update the coverage test
in `tests/test_conversion.py`.

```sh
mkdir -p build
.venv/bin/python -m fontTools.subset NotoSansSC.ttf \
  --text=' ―′龍城市已建成' --output-file=build/subset.ttf
.venv/bin/python -m fontTools.varLib.instancer build/subset.ttf wght=400 \
  --update-name-table --output horisont_press/fonts/fallback.ttf
```

The print document sets `lang="ru"` and uses WeasyPrint’s automatic hyphenation with the Russian Pyphen dictionary. Words of five letters or more can break with at least two letters on either side. The stylesheet leaves nearly full lines alone and requires a four-letter suffix when hyphenating the final word of a prose paragraph. Only printed URLs get arbitrary wrapping opportunities. A bibliography within an article uses smaller type. An article that opens with a list of links keeps the body type and justification.

The parser applies issue-specific fixes from `ISSUE_CORRECTIONS` in `core.py` before checking the text and image order. For a new issue, register an `issue_N.py` function there using the number printed in the index. Match the article and the affected text, as in `issue_86.py`. Keep general WordPress parsing in `core.py`.

WeasyPrint right-aligns wrapped verse endings and keeps illustrations with their captions and framed book listings together when they fit. A block larger than a column may still split. Check unusually long listings and new table structures in the rendered proof.

EPUB retains numbered notes at the end of the article. For print, `pdf.py` moves a final notes section to the foot of the page when each number has one matching superscript. The proof locates each call and aligns the note under its column. A tighter layout is rejected if it separates a note from its call.

The print layout keeps a 9 pt gap between successive figures. After a single figure or the last in a series, the next block supplies the usual spacing. This lets WeasyPrint fit the complete figure and caption with as little as 2 pt left at the bottom of a column, without cropping the artwork. In galleries and at the end of a section, a second illustration can use a smaller height limit to fit the column.

When consecutive illustrations split across columns or pages and leave a gap of at least 20% of the page height, the PDF proof measures both stacks, including captions. It estimates the reduction in 5% steps. For images with a shared caption, it measures the space after the preceding paragraph and uses finer 1% steps to fit the whole figure there. In both cases it limits the reduction to 20%, preserves caption size and image spacing, and checks the new placement before keeping the change. Linked images and adverts are excluded.

For articles that spill onto 20% or less of a final page or end with a linked banner, the exporter measures the article rectangles in WeasyPrint 70’s page anchors. It tries slightly tighter line and block spacing first. A second setting allows 10 pt body text instead of 10.25 pt and reduces the maximum printed dimensions of single illustrations by about 5%. The first setting that saves a page applies to the whole article. Otherwise the original layout stays in place. These extra passes can increase build time. WeasyPrint renders the entire selected edition together so the contents, links and folios agree.

The parser targets Astra Nova’s WordPress issue structure with a numbered month, a cumulative issue number, a year and a «Содержание» heading. Major template changes, new writing systems or unusually large indivisible inserts may require adjustments. The program reports unrecognized source structures, source mismatches and missing local resources. The paper design uses the supplied issue 82 as a reference. It repaginates from the web edition.

## Checks

GitHub Actions runs `Lint` (Ruff checks and formatting) and `Tests` (the offline suite on
Python 3.12) on pull requests and pushes to `master`. Each push builds the tip of the
branch after both checks pass. The workflow runs the CLI and conversion tests inside
the image before publishing `latest`. Pull requests have read-only permissions.

To block merges on failed checks, protect `master` in the repository settings. Require
the GitHub Actions checks `Lint` and `Tests` and disallow bypasses. Leave `Publish Docker
image` out of the required checks because it runs only after a push to `master`.

Dependabot checks Python dependencies, GitHub Actions and the Docker base image weekly.
It proposes updates through pull requests that run the same checks.

Run the synthetic tests without network access.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

For the full regression suite install the `check` extra and build issues 82 and 86 once. The proof tests use the local cache and the two pairs of finished files.

```sh
.venv/bin/python -m horisont_press https://astra-nova.org/issues/horisont/horisont-n-82/
.venv/bin/python -m horisont_press https://astra-nova.org/issues/horisont/horisont-n-86/
HORISONT_PRESS_PROOF=1 .venv/bin/python -m unittest discover -s tests -v
```

The proof suite checks issue-specific editorial cases, reading order, illustration order and dimensions, JPEG stream identity, EPUB image fidelity and credits, PDF text bounds, listing frames, internal navigation, printed page numbers and EPUB reflow at two screen sizes. It ignores layout whitespace and discretionary hyphens when comparing rendered text. Set `HORISONT_PRESS_CACHE` and `HORISONT_PRESS_OUTPUT` for nondefault paths. The reference counts correspond to the editions downloaded for this project. Review unexpected differences before updating them. For standards validation, run [EPUBCheck](https://www.w3.org/publishing/epubcheck/) on each EPUB.

## Editorial regression guide

These groups refer to the supplied issue 82 correction numbers. Check the result by article instead of relying on the original page numbers.

| Notes | Expected result |
| --- | --- |
| 1–5 | Scripts and sharing widgets excluded. Actual rubric in the contents and opening band. Preserve punctuation and bold review titles. |
| 6–12 | Retain scene spaces, epigraphs, verse lines, hanging continuations, song emphasis and stanza breaks. |
| 13–17 | Respect inline bold and italics, continuation notices, species names, heading levels and subtitles before summaries. |
| 18–25 | Keep paired images in one column with their caption. Style detached captions, section headings and inline emphasis separately. |
| 26–33 | Preserve the lead, quote paragraphs, continuation lines, multi-line captions, film titles and verse quotations. |
| 34–43 | Flow the house advert directly after the review. Keep listing borders, body copy and actual covers together, including deeply nested blocks. Omit invented author labels. |
| 44–48 | Keep editorial introductions and translator credits styled. Keep asterisks with following text. Protect author names and place the subtitle before the summary. |

## License

Horisont Press is licensed under the [MIT + No Capture License (MITNC-1.1)](LICENSE).
See the [upstream license](https://github.com/the-shop/mitnc/tree/v1.1) for background.

PT Serif and PT Sans by ParaType and the small Noto Sans SC fallback subset are bundled under the SIL Open Font License. See the license files in `horisont_press/fonts`. Original writing and artwork belong to their respective rights holders. The magazine content, source cache and generated editions are separate from the Python package.
