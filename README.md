# bumpwise

Know if a dependency upgrade breaks your code before you merge. A GitHub Action that comments on Dependabot & Renovate PRs with the API changes and changelog behavior changes that actually hit your call sites, with file and line.

One comment per PR, updated on every run. When in doubt, bumpwise says "to check", never "breaking".

## Example comment

```
🔍 bumpwise — pydantic 1.10.13 → 2.5.0        Verdict: ⚠️ breaking

Signature changes that affect your code (1)
- app/settings.py:3 — `BaseSettings` : class no longer exists

Behavior changes to check (1)
- app/models.py:10 — `Field` : “raise `TypeError` in `Field` and `PrivateAttr`” (changelog v2.0a4)
  - 💡 You call `Field` with `regex`, removed in v2: use `pattern` instead.

Nothing else in the changelog or migration guide concerns the symbols you use.
<sub>Static analysis + AI; does not replace your tests.</sub>
```

Only signature changes found by static analysis ([willitbreak](https://pypi.org/project/willitbreak/)) can produce a "breaking" verdict. The AI part only flags points "to check": each one quotes the exact changelog sentence it comes from, followed by a short AI-written hint (💡) on what to check in your code.

The comment can also be written in French (`language: fr`).

## Setup

Add `.github/workflows/bumpwise.yml`:

```yaml
on: pull_request
permissions: { pull-requests: write, contents: read }
concurrency: { group: "bumpwise-${{ github.event.pull_request.number }}", cancel-in-progress: true }
jobs:
  bumpwise:
    if: github.event.pull_request.user.login == 'dependabot[bot]' || github.event.pull_request.user.login == 'renovate[bot]'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: mike-sip/bumpwise@v1
        with:
          llm-api-key: ${{ secrets.ANTHROPIC_API_KEY }}   # optional
          fail-on-breaking: false                         # default
```

Keep the default `GITHUB_TOKEN`: the comment is found again through its author `github-actions[bot]`, and a personal token would create duplicate comments.

Without an AI key, bumpwise runs in degraded mode: signature changes only.

### Why does my first run do nothing?

Workflows triggered by a Dependabot PR are treated as if they came from a fork (checked against GitHub's docs, "Automating Dependabot with GitHub Actions" and "Troubleshooting Dependabot on GitHub Actions"):

- Only **Dependabot secrets** are available, not Actions secrets. Create `ANTHROPIC_API_KEY` under *Settings > Secrets and variables > Dependabot*, with exactly the same name. Otherwise the key is empty and the changelog analysis is silently skipped.
- The `GITHUB_TOKEN` is **read-only** by default there. The workflow's `permissions: { pull-requests: write, contents: read }` block is required for the comment to be posted.
- The actor is `dependabot[bot]`, hence the workflow's `if`. It checks the PR author so that it still works when a human re-runs the job.

Renovate PRs (GitHub App) are regular PRs from the repository: Actions secrets are available there. If you use both, create the key in both places.

## Inputs

| Input | Default | Description |
|---|---|---|
| `llm-api-key` | `""` | Anthropic API key for the changelog analysis. Optional. |
| `fail-on-breaking` | `"false"` | Fail the job when the verdict is "breaking". |
| `llm-model` | `"claude-opus-5-5"` | Model used for the changelog analysis. |
| `import-names` | `""` | Package=module mappings when the names differ. |
| `language` | `"en"` | Language of the comment: `en` or `fr`. |
| `github-token` | `${{ github.token }}` | Token used to read the PR and post the comment. |

### `import-names`

By default the import name is derived from the package name, with built-in mappings for common mismatches (PyYAML → `yaml`, Pillow → `PIL`, beautifulsoup4 → `bs4`, …). For other cases, declare them, comma-separated:

```yaml
with:
  import-names: "my-dist=my_module, other-dist=other"
```

## Command line

To try it locally:

```
bumpwise check pydantic --from 1.10.13 --to 2.5.0 .
```

Options: `--import-name`, `--model`, `--language`, `--fail-on-breaking`. The AI key is read from `ANTHROPIC_API_KEY`, an optional GitHub token from `GITHUB_TOKEN`.

## What is sent to the AI provider

Only if you provide a key: the changelog and migration guide entries that name a symbol your code uses, and 7-line snippets of your code around those usages (with file paths and line numbers). Nothing else. Without a key, nothing leaves the CI.

## Cost

The AI part is billed to your Anthropic key, per PR: one call to extract the relevant
changelog entries, one to judge them against your code, and only when the changelog names
a symbol you use (otherwise no call at all). The job log prints the tokens used and an
estimate, e.g. `bumpwise: AI usage 5210 input + 640 output tokens (about $0.0336 with claude-opus-5-5)`.

To pay less, pick a cheaper model:

```yaml
with:
  llm-model: claude-sonnet-5-5   # about half the price of the default
```

A Claude Pro/Max subscription cannot be used instead of an API key: Anthropic does not
allow third-party tools to use claude.ai logins.

## Accuracy

`bench/` holds small projects with known breaking upgrades (pydantic 2, SQLAlchemy 2,
numpy 2, pandas 2, urllib3 2) and one harmless upgrade; every line that really breaks is
marked. Static analysis alone (no AI key), today:

| | |
|---|---|
| Breaks found | 4 / 19 (21 %) |
| False alarms | 0 |
| Missed breaks whose symbol the changelog or migration guide names | 15 |

Those 15 are what the AI part can catch on top, at best: every missed break is at least
shown to it. How many it really confirms has not been measured yet.
Run it yourself (network needed; the AI part runs, and is billed, if `ANTHROPIC_API_KEY` is set):

```
uv run python bench/run.py
```

## Limitations

- Python only.
- Dependabot and Renovate PRs only, not hand-written upgrades.
- Dependency files over 100 MB (GitHub contents API limit) are not read; a warning is printed in the logs.
- The analysis does not replace your tests, and does not propose automatic fixes.
- A newly required parameter is reported when the call provably omits it (neither named nor passed positionally); calls that unpack `*args` or `**kwargs` are not judged.
- Behavior changes are only found if the changelog (GitHub releases or the packaged changelog file) or, for a major upgrade, a migration guide in the package's GitHub repository mentions them. Guides are read from the default branch; guides hosted only on a docs site are not seen.
- Methods called on objects returned by the library (`df.append(...)`) are only seen by the AI part, from the changelog: static analysis does not know the object's class. A variable is followed through the whole file, ignoring scopes.
- willitbreak is in beta; its version is pinned.

## License

MIT
