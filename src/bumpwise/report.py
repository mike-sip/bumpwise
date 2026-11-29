"""Markdown rendering of the pull request comment."""

from __future__ import annotations

from bumpwise.models import (
    BehaviorStatus,
    PackageReport,
    overall_verdict,
    verdict,
)

MARKER = "<!-- bumpwise:comment -->"
MAX_COMMENT_CHARS = 60_000

_FOOTER = "<sub>Analyse statique + IA ; ne remplace pas tes tests.</sub>"
_TRUNCATION_RESERVE = 120
_SEPARATOR = " " * 8


def _clean(text: str) -> str:
    """Neutralize untrusted text: no HTML, no mentions, single line."""
    text = text.replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
    return " ".join(text.split())


def _code(text: str) -> str:
    return f"`{_clean(text).replace('`', chr(39))}`"


def _strip_package_prefix(symbol: str) -> str:
    _head, sep, rest = symbol.partition(".")
    return rest if sep and rest else symbol


class _Lines:
    """Output lines with a character budget applied to finding lines only."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.size = 0
        self.limit = MAX_COMMENT_CHARS - len(MARKER) - len(_FOOTER) - _TRUNCATION_RESERVE
        self.skipped = 0

    def add(self, line: str) -> None:
        self.lines.append(line)
        self.size += len(line) + 1

    def add_finding(self, line: str) -> None:
        if self.skipped == 0 and self.size + len(line) + 1 <= self.limit:
            self.add(line)
        else:
            self.skipped += 1


def _header(reports: list[PackageReport]) -> str:
    overall = overall_verdict(reports)
    if len(reports) == 1:
        update = reports[0].update
        title = f"{_clean(update.name)} {_clean(update.old)} → {_clean(update.new)}"
    else:
        title = f"{len(reports)} paquets mis à jour"
    return f"## 🔍 bumpwise — {title}{_SEPARATOR}Verdict : {overall.emoji} {overall.label}"


def _render_package(out: _Lines, report: PackageReport) -> None:
    if report.signature_error:
        out.add(f"Changements de signature : non analysés ({_clean(report.signature_error)}).")
        out.add("")
    elif report.signatures:
        out.add(f"**Changements de signature qui touchent ton code ({len(report.signatures)})**")
        for finding in report.signatures:
            symbol = _code(_strip_package_prefix(finding.symbol))
            for loc in finding.locations:
                out.add_finding(
                    f"- {_clean(loc.path)}:{loc.line} — {symbol} : {_clean(finding.detail)}"
                )
        out.add("")

    if report.behavior:
        out.add(f"**Changements de comportement à vérifier ({len(report.behavior)})**")
        for item in report.behavior:
            out.add_finding(
                f"- {_clean(item.location.path)}:{item.location.line} — {_code(item.symbol)}"
                f" : « {_clean(item.source_sentence)} » (changelog v{_clean(item.version)})"
            )
        out.add("")

    if report.behavior_status is BehaviorStatus.ANALYZED:
        out.add("Rien d'autre dans le changelog ne concerne les symboles que tu utilises.")
    elif report.behavior_status is BehaviorStatus.NO_KEY:
        out.add("Changements de comportement : non analysés (aucune clé IA configurée).")
    else:
        reason = _clean(report.behavior_reason or "raison inconnue")
        out.add(f"Changements de comportement : non analysés ({reason}).")


def render(reports: list[PackageReport]) -> str:
    out = _Lines()
    out.add(MARKER)
    out.add(_header(reports))
    out.add("")

    used = [r for r in reports if r.used]
    for report in used:
        if len(reports) > 1:
            v = verdict(report)
            update = report.update
            out.add(
                f"### {_clean(update.name)} {_clean(update.old)} → {_clean(update.new)}"
                f" — {v.emoji} {v.label}"
            )
            out.add("")
        _render_package(out, report)
        out.add("")

    unused = sorted(_clean(r.update.name) for r in reports if not r.used)
    if unused:
        out.add(f"Non importés directement par ton code : {', '.join(unused)}")
        out.add("")

    if out.skipped:
        out.add(f"… et {out.skipped} autres emplacements non affichés")
        out.add("")
    out.add(_FOOTER)
    return "\n".join(out.lines)


