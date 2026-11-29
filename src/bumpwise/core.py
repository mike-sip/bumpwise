"""Orchestration of one package update check."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx

from bumpwise.behavior import analyze_behavior
from bumpwise.changelog import ChangelogError, fetch_changelog
from bumpwise.i18n import DEFAULT_LANGUAGE
from bumpwise.llm import LLM, LLMError
from bumpwise.models import BehaviorStatus, PackageReport, PackageUpdate, Reason
from bumpwise.signatures import SignatureError, check_signatures
from bumpwise.usages import UsageIndex, default_import_name, index_usages

_MAX_LISTED_UNPARSED = 5


def _file_list(paths: list[str] | tuple[str, ...]) -> str:
    shown = ", ".join(paths[:_MAX_LISTED_UNPARSED])
    more = " …" if len(paths) > _MAX_LISTED_UNPARSED else ""
    return f"{shown}{more}"


def _unparsed_reason(unparsed: list[str]) -> Reason:
    return Reason("unparsable_files", _file_list(unparsed))


def _internal_error(e: Exception) -> Reason:
    return Reason("internal_error", type(e).__name__)


def _analyze_signatures(
    report: PackageReport,
    root: Path,
    import_name: str,
    signature_checker: Callable | None,
) -> None:
    kwargs = {} if signature_checker is None else {"checker": signature_checker}
    try:
        result = check_signatures(report.update, root, import_name=import_name, **kwargs)
        report.signatures = result.findings
        if result.unparsed:
            # Files skipped by willitbreak must not read as "no impact".
            report.signature_error = Reason("skipped_files", _file_list(result.unparsed))
    except SignatureError as e:
        report.signature_error = Reason("signature_tool_error", str(e))
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        report.signature_error = _internal_error(e)


def _analyze_behavior(
    report: PackageReport,
    index: UsageIndex,
    import_name: str,
    llm: LLM | None,
    http: httpx.Client | None,
    github_token: str | None,
    language: str,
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
        report.behavior = analyze_behavior(changelog, index, import_name, llm, language=language)
        report.behavior_status = BehaviorStatus.ANALYZED
    except ChangelogError as e:
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = Reason(e.key, e.detail)
    except LLMError:
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = Reason("invalid_ai_response")
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        report.behavior_status = BehaviorStatus.NOT_ANALYZED
        report.behavior_reason = _internal_error(e)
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
    language: str = DEFAULT_LANGUAGE,
) -> PackageReport:
    """Analyze one update. Never raises for an analysis error."""
    import_name = import_name or default_import_name(update.name)
    try:
        index = index_usages(root, import_name)
    except Exception as e:  # noqa: BLE001 - run_check never raises for an analysis error
        return PackageReport(update, used=True, signature_error=_internal_error(e))
    if index.empty:
        if index.unparsed:
            return PackageReport(update, used=True, signature_error=_unparsed_reason(index.unparsed))
        return PackageReport(update, used=False)

    report = PackageReport(update)
    _analyze_signatures(report, root, import_name, signature_checker)
    _analyze_behavior(report, index, import_name, llm, http, github_token, language)
    return report
