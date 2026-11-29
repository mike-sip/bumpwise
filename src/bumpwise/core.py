"""Orchestration of one package update check."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx

from bumpwise.behavior import analyze_behavior
from bumpwise.changelog import ChangelogError, fetch_changelog
from bumpwise.llm import LLM, LLMError
from bumpwise.models import BehaviorStatus, PackageReport, PackageUpdate
from bumpwise.signatures import SignatureError, check_signatures
from bumpwise.usages import UsageIndex, default_import_name, index_usages

_MAX_LISTED_UNPARSED = 5


def _unparsed_message(unparsed: list[str]) -> str:
    shown = ", ".join(unparsed[:_MAX_LISTED_UNPARSED])
    more = " …" if len(unparsed) > _MAX_LISTED_UNPARSED else ""
    return f"fichiers non analysables : {shown}{more}"


def _analyze_signatures(
    report: PackageReport,
    root: Path,
    import_name: str,
    signature_checker: Callable | None,
) -> None:
    kwargs = {} if signature_checker is None else {"checker": signature_checker}
    try:
        report.signatures = check_signatures(
            report.update, root, import_name=import_name, **kwargs
        )
    except SignatureError as e:
        report.signature_error = str(e)
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        report.signature_error = f"erreur interne : {type(e).__name__}"


def _analyze_behavior(
    report: PackageReport,
    index: UsageIndex,
    import_name: str,
    llm: LLM | None,
    http: httpx.Client | None,
    github_token: str | None,
) -> None:
    if llm is None:
        report.behavior_status = BehaviorStatus.NO_KEY
        return
    owns_http = http is None
    client = httpx.Client(timeout=30) if http is None else http
    try:
        update = report.update
        changelog = fetch_changelog(
            update.name, update.old, update.new, http=client, github_token=github_token
        )
        report.behavior = analyze_behavior(changelog, index, import_name, llm)
        report.behavior_status = BehaviorStatus.ANALYZED
    except ChangelogError as e:
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = str(e)
    except LLMError:
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = "réponse IA invalide"
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = f"erreur interne : {type(e).__name__}"
    finally:
        if owns_http:
            client.close()


def run_check(
    update: PackageUpdate,
    root: Path,
    *,
    llm: LLM | None,
    import_name: str | None = None,
    http: httpx.Client | None = None,
    github_token: str | None = None,
    signature_checker: Callable | None = None,
) -> PackageReport:
    """Analyze one update. Never raises for an analysis error."""
    import_name = import_name or default_import_name(update.name)
    try:
        index = index_usages(root, import_name)
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        return PackageReport(
            update, used=True, signature_error=f"erreur interne : {type(e).__name__}"
        )
    if index.empty:
        if index.unparsed:
            return PackageReport(update, used=True, signature_error=_unparsed_message(index.unparsed))
        return PackageReport(update, used=False)

    report = PackageReport(update)
    _analyze_signatures(report, root, import_name, signature_checker)
    _analyze_behavior(report, index, import_name, llm, http, github_token)
    return report
