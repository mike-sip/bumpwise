"""Benchmark: run bumpwise on cases with known breaks and score the result.

Each case is a directory under bench/cases with a case.json
({"package", "from", "to", "import_name"?}) and Python code where every line that
really breaks ends with `# BREAK`, and every line that may be flagged (deprecations)
ends with `# ALLOWED`. Anything else bumpwise flags counts as a false alarm.

    uv run python bench/run.py [case ...]

Needs network (PyPI, GitHub). The AI part runs only if ANTHROPIC_API_KEY is set,
and is billed to that key; GITHUB_TOKEN raises the GitHub rate limit.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import httpx

from bumpwise.behavior import _components, _excerpt, _normalize
from bumpwise.changelog import ChangelogError, fetch_changelog
from bumpwise.core import run_check
from bumpwise.llm import DEFAULT_MODEL, AnthropicLLM
from bumpwise.models import GUIDE_LABEL, PackageReport, PackageUpdate
from bumpwise.usages import default_import_name, index_usages

CASES = Path(__file__).parent / "cases"
_MARK = re.compile(r"#\s*(BREAK|ALLOWED)\b")


def markers(root: Path) -> tuple[set[str], set[str]]:
    """`path:line` of the `# BREAK` lines and of the `# ALLOWED` lines."""
    expected: set[str] = set()
    allowed: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            if match := _MARK.search(line):
                target = expected if match[1] == "BREAK" else allowed
                target.add(f"{path.relative_to(root).as_posix()}:{number}")
    return expected, allowed


def flagged(report: PackageReport) -> set[str]:
    locations = {f"{loc.path}:{loc.line}" for s in report.signatures for loc in s.locations}
    return locations | {f"{b.location.path}:{b.location.line}" for b in report.behavior}


def visible_to_ai(case: Path, meta: dict, lines: set[str]) -> tuple[set[str], str]:
    """Lines among `lines` whose symbol is named in the changelog entries sent to the AI.

    The ceiling of what the AI pass can catch, measured without calling it.
    """
    import_name = meta.get("import_name") or default_import_name(meta["package"])
    index = index_usages(case, import_name)
    try:
        with httpx.Client(timeout=30) as http:
            log = fetch_changelog(
                meta["package"], meta["from"], meta["to"],
                http=http, github_token=os.environ.get("GITHUB_TOKEN"),
            )
    except ChangelogError as e:
        return set(), f"changelog: {e.key}"
    text = _normalize(_excerpt(log, index, import_name).text)
    visible = set()
    for usage in index.usages:
        where = f"{usage.location.path}:{usage.location.line}"
        parts = _components(usage.qualname, import_name)
        word = rf"(?<![a-z0-9]){re.escape(_normalize(parts[-1]))}(?![a-z0-9])" if parts else None
        if where in lines and word and re.search(word, text):
            visible.add(where)
    guides = sum(s.version == GUIDE_LABEL for s in log.sections)
    return visible, f"{len(log.sections) - guides} changelog sections, {guides} guides"


def _notes(report: PackageReport) -> str:
    notes = []
    if report.signature_error:
        notes.append(f"signatures: {report.signature_error.key} {report.signature_error.detail}")
    if report.behavior_reason:
        notes.append(f"AI: {report.behavior_reason.key} {report.behavior_reason.detail}")
    return "; ".join(notes)[:120]


def main(names: list[str]) -> int:
    key = os.environ.get("ANTHROPIC_API_KEY")
    llm = AnthropicLLM(key, os.environ.get("BUMPWISE_MODEL", DEFAULT_MODEL)) if key else None
    dirs = [CASES / n for n in names] if names else sorted(p for p in CASES.iterdir() if p.is_dir())
    header = "| case | breaks | found | missed | false alarms |"
    header += " notes |" if llm else " missed but named in changelog/guide | sources |"
    rows = [header, "|" + "---|" * (header.count("|") - 1)]
    totals = [0, 0, 0, 0]
    details = []
    for case in dirs:
        meta = json.loads((case / "case.json").read_text(encoding="utf-8"))
        report = run_check(
            PackageUpdate(meta["package"], meta["from"], meta["to"]),
            case,
            llm=llm,
            import_name=meta.get("import_name"),
            github_token=os.environ.get("GITHUB_TOKEN"),
        )
        expected, allowed = markers(case)
        got = flagged(report)
        found, missed, extra = expected & got, expected - got, got - expected - allowed
        row = f"| {case.name} | {len(expected)} | {len(found)} | {len(missed)} | {len(extra)} "
        if llm:
            row += f"| {_notes(report)} |"
        else:
            visible, sources = visible_to_ai(case, meta, missed)
            totals[3] += len(visible)
            row += f"| {len(visible)} | {sources} |"
            details += [f"- {case.name} named in changelog/guide: {loc}" for loc in sorted(visible)]
        totals[:3] = [totals[0] + len(expected), totals[1] + len(found), totals[2] + len(extra)]
        rows.append(row)
        for label, locations in (("missed", missed), ("false alarm", extra)):
            details += [f"- {case.name} {label}: {loc}" for loc in sorted(locations)]
    expected_total, found_total, extra_total, visible_total = totals
    recall = f"{100 * found_total / expected_total:.0f} %" if expected_total else "n/a"
    print(f"AI: {'on (' + llm.model + ')' if llm else 'off (no ANTHROPIC_API_KEY)'}\n")
    print("\n".join(rows))
    print(f"\nFound {found_total}/{expected_total} breaks ({recall}), {extra_total} false alarms.")
    if llm:
        print(llm.usage_line())
    else:
        print(f"Missed breaks whose symbol the changelog/guide names (AI ceiling): {visible_total}.")
    if details:
        print("\n" + "\n".join(details))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
