"""Markdown rendering of the pull request comment."""

from __future__ import annotations

import re

from bumpwise.i18n import DEFAULT_LANGUAGE, t
from bumpwise.models import (
    GUIDE_LABEL,
    BehaviorStatus,
    PackageReport,
    Reason,
    Verdict,
    overall_verdict,
    verdict,
)

MARKER = "<!-- bumpwise:comment -->"
MAX_COMMENT_CHARS = 60_000

_TRUNCATION_RESERVE = 120
_SEPARATOR = " " * 8


_MAX_FIELD_CHARS = 500
_MAX_EXPLANATION_CHARS = 300
_ISSUE_REF_RE = re.compile(r"#(?=\d)")


def _source(version: str, lang: str) -> str:
    if version == GUIDE_LABEL:
        return t(lang, "beh_source_guide")
    return t(lang, "beh_source", version=_clean(version))


def _neutral(text: str) -> str:
    """No HTML (so the hidden marker can't be forged), no mentions, single line."""
    text = text.replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
    return " ".join(text.split())


def _clean(text: str, limit: int = _MAX_FIELD_CHARS) -> str:
    """Neutralize untrusted text shown as Markdown.

    Links and images are defused (``[x](url)`` would hide the real target), and
    ``#123`` would auto-link to an unrelated issue of the user's repository.
    """
    text = _neutral(text).replace("[", r"\[").replace("]", r"\]")
    text = _ISSUE_REF_RE.sub("#\u200b", text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def _code(text: str) -> str:
    return f"`{_neutral(text)[:_MAX_FIELD_CHARS].replace('`', chr(39))}`"


def _strip_package_prefix(symbol: str) -> str:
    _head, sep, rest = symbol.partition(".")
    return rest if sep and rest else symbol


class _Lines:
    """Output lines with a character budget applied to finding lines only."""

    def __init__(self, footer: str) -> None:
        self.lines: list[str] = []
        self.size = 0
        self.limit = MAX_COMMENT_CHARS - len(MARKER) - len(footer) - _TRUNCATION_RESERVE
        self.skipped = 0

    def add(self, line: str) -> None:
        self.lines.append(line)
        self.size += len(line) + 1

    def add_finding(self, line: str) -> None:
        if self.skipped == 0 and self.size + len(line) + 1 <= self.limit:
            self.add(line)
        else:
            self.skipped += 1


def _label(lang: str, v: Verdict) -> str:
    return f"{v.emoji} {t(lang, f'verdict.{v.name}')}"


def _reason(lang: str, reason: Reason | None) -> str:
    if reason is None:
        return t(lang, "reason.unknown")
    return _clean(t(lang, f"reason.{reason.key}", detail=reason.detail))


def _header(reports: list[PackageReport], lang: str) -> str:
    if len(reports) == 1:
        update = reports[0].update
        title = f"{_clean(update.name)} {_clean(update.old)} → {_clean(update.new)}"
    else:
        title = t(lang, "title_many", n=len(reports))
    overall = _label(lang, overall_verdict(reports))
    return f"## 🔍 bumpwise — {title}{_SEPARATOR}{t(lang, 'verdict')} {overall}"


def _render_package(out: _Lines, report: PackageReport, lang: str) -> None:
    error = report.signature_error
    if error is not None and error.key == "skipped_files":
        out.add(t(lang, "sig_skipped", files=_clean(error.detail)))
        out.add("")
    elif error is not None:
        out.add(t(lang, "sig_not_analyzed", reason=_reason(lang, error)))
        out.add("")
    if report.signatures:
        out.add(f"**{t(lang, 'sig_heading', n=len(report.signatures))}**")
        for finding in report.signatures:
            symbol = _code(_strip_package_prefix(finding.symbol))
            for loc in finding.locations:
                out.add_finding(
                    f"- {_clean(loc.path)}:{loc.line} — {symbol} : {_clean(finding.detail)}"
                )
        out.add("")

    if report.behavior:
        out.add(f"**{t(lang, 'beh_heading', n=len(report.behavior))}**")
        for item in report.behavior:
            line = (
                f"- {_clean(item.location.path)}:{item.location.line} — {_code(item.symbol)}"
                f" : {t(lang, 'beh_quote', sentence=_clean(item.source_sentence))}"
                f" ({_source(item.version, lang)})"
            )
            explanation = _clean(item.explanation, limit=_MAX_EXPLANATION_CHARS)
            if explanation:
                # AI-written advice: untrusted like the changelog, so cleaned and capped.
                line += f"\n  - 💡 {explanation}"
            out.add_finding(line)
        out.add("")

    if report.behavior_status is BehaviorStatus.ANALYZED:
        out.add(t(lang, "beh_nothing_else"))
    elif report.behavior_status is BehaviorStatus.NO_KEY:
        out.add(t(lang, "beh_no_key"))
    else:
        out.add(t(lang, "beh_not_analyzed", reason=_reason(lang, report.behavior_reason)))


def render(reports: list[PackageReport], language: str = DEFAULT_LANGUAGE) -> str:
    lang = language
    footer = t(lang, "footer")
    out = _Lines(footer)
    out.add(MARKER)
    out.add(_header(reports, lang))
    out.add("")

    used = [r for r in reports if r.used]
    for report in used:
        if len(reports) > 1:
            v = verdict(report)
            update = report.update
            out.add(
                f"### {_clean(update.name)} {_clean(update.old)} → {_clean(update.new)}"
                f" — {_label(lang, v)}"
            )
            out.add("")
        _render_package(out, report, lang)
        out.add("")

    unused = sorted(_clean(r.update.name) for r in reports if not r.used)
    if unused:
        out.add(t(lang, "unused", names=", ".join(unused)))
        out.add("")

    if out.skipped:
        out.add(t(lang, "truncated", n=out.skipped))
        out.add("")
    out.add(footer)
    body = "\n".join(out.lines)
    if len(body) <= MAX_COMMENT_CHARS:
        return body
    # Last resort (many packages, long names): never exceed what GitHub accepts.
    note = t(lang, "clamped")
    room = MAX_COMMENT_CHARS - len(footer) - len(note) - 2
    head = "\n".join(out.lines[:-1])[:room].rsplit("\n", 1)[0]
    return f"{head}\n{note}\n{footer}"


