# Repository Guidelines

## Project Structure

Horisont Press converts a Горизонт issue index into a reflowable EPUB and a two-column A4 PDF. The CLI starts in `horisont_press/__main__.py`.

- `download.py` caches source pages and images. `core.py` parses articles into the shared types in `model.py`.
- `images.py` prepares artwork for both editions. `markup.py` generates shared XHTML.
- `epub.py` and `pdf.py` package each edition. Edit `epub.css` for reflow and `print.css` for pagination. Both use `fonts.css` and the licensed fonts in `horisont_press/fonts/`.

Keep parsing fixes in `core.py` so both editions preserve the source’s reading order, punctuation, and credits.

## Setup and Local Builds

Use Python 3.10 or newer. PDF export requires WeasyPrint’s native dependencies, including Pango (`brew install pango` on macOS). From the repository root, install the package in editable mode with the development tools.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[check]'
python -m horisont_press https://astra-nova.org/issues/horisont/horisont-n-86/
```

The last command builds both editions under `output/epub/` and `output/pdf/`. Add `--format epub` to skip the PDF engine or `--offline` to reuse a populated `.cache/`. Keep downloads and generated editions out of Git.

## Coding Style

Use four spaces, `snake_case` for functions and variables, and `PascalCase` for classes. Ruff targets Python 3.10 with a 100-character line length. Run `ruff check .` for lint and import checks and `ruff format --check .` for formatting.

## Testing

Use `unittest` and name test methods `test_*` in `tests/test_*.py`. Add a focused regression test for each fix. No numeric coverage threshold is configured.

- Run `python -m unittest discover -s tests -v` for offline synthetic tests.
- For full regression checks, build both formats for issues 82 and 86 using the URL pattern above. Run `HORISONT_PRESS_PROOF=1 python -m unittest discover -s tests -v`. Inspect differences before changing expected counts.

## Commits and Completion

1. Run `git status --short --untracked-files=all` before starting. Identify any existing work and keep it separate from your changes.
2. As soon as each logical change is complete and checked, commit it separately with its tests and related documentation. This applies to code, configuration, workflows, documentation and repository instructions. Use a short, imperative subject such as `Keep paired illustrations with their caption`.
3. After the last check and commit, run `git status --porcelain=v1 --untracked-files=all`. The output must be empty before reporting completion. Resolve every staged, unstaged or untracked file from the task. Remove only your own temporary files. If unrelated work prevents a clean tree, preserve it and report the affected paths.
4. Check publication separately with `git status --short --branch`. A clean working tree can still have unpublished commits. When the task requires publication, verify the remote branch and the GitHub Actions result. Report any unpublished commits or blocked checks explicitly.

## Pull Requests

Before merging a PR into `master`, verify that GitHub Actions reports both `Lint` and `Tests` as successful for the current PR head. If either check is missing, pending, skipped, cancelled or failed, leave the PR open. Recheck after any new commits.

In pull requests, describe the behavior change, link related issues, and list checks run. For layout changes, include before-and-after screenshots labeled by issue and article so reviewers can compare across page breaks.
