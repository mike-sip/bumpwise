# Changelog

## 1.1.0 — 2026-12-05

### Features

- **Migration guides**: for a major upgrade, migration guides and "what's new" pages found in the package's GitHub repository are read along with the changelog. Findings from them are labeled "migration guide".
- **AI cost in the logs**: tokens used and an estimated price are printed after each run.
- **Methods of library objects**: calls such as `df.append(...)` on `df = pd.read_csv(...)`, or `conn.execute(...)` in `with engine.connect() as conn`, are now matched against the changelog. When the class is unknown, only a changelog entry naming `SomeClass.method` can match, and the AI judges it from the code.
- **Benchmark** (`bench/`): projects with known breaking upgrades, scored for breaks found, missed and false alarms.

### Fixes

- Only changelog entries naming a used symbol as a whole word are sent to the AI (`get` no longer keeps entries about "target").
- Files starting with a UTF-8 BOM are now analyzed instead of being listed as "to check".
- A newly required parameter is now reported when the call passes too few positional arguments or when the parameter is keyword-only, not only for calls without arguments.

## 1.0.0 — 2026-11-29

First release.

bumpwise is a GitHub Action (and a `bumpwise check` CLI) that comments on Dependabot and Renovate PRs touching Python packages, with the changes that actually hit your code.

### Features

- **Signature changes** that affect your call sites, with file and line, from static analysis ([willitbreak](https://pypi.org/project/willitbreak/) 0.1.3, pinned).
- **Behavior changes** from the changelog (GitHub releases merged with the packaged changelog file, pre-release notes included), extracted by Claude with your own API key and matched against an `ast` index of your code. Each one quotes the exact changelog sentence and adds a short hint (💡) on what to check.
- **One comment per PR**, updated on every run, with a verdict: no impact detected / to check / breaking.
- Grouped updates, `requirements*.txt`, `pyproject.toml` (PEP 621, dependency groups, Poetry), `poetry.lock`, `uv.lock` and `Pipfile.lock`.
- Comment in English (default) or French (`language: fr`).
- Works without an AI key (signature changes only).

### Safety

- Only signature changes can produce "breaking"; AI findings are at most "to check", and an AI finding needs a verbatim changelog sentence that names the symbol and a matching usage in your code.
- Never fails your CI unless `fail-on-breaking: true`; internal errors become warnings.
- Only the changelog entries naming symbols you use and 7-line snippets around those usages are sent to the AI provider, and only with your key.
- Untrusted text (changelog, AI output) is neutralized in the comment: no HTML, links, images or mentions.

### Known limitations

- Python only; Dependabot and Renovate PRs only.
- A newly required parameter is only reported when the call clearly omits it.
- Changes documented only in a migration guide are not seen.
- Files willitbreak cannot parse (e.g. a UTF-8 BOM) are listed as "to check", not analyzed.
