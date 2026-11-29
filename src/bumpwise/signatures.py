"""Adapter around willitbreak: the only module that knows about it."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import willitbreak

from bumpwise.models import Location, PackageUpdate, SignatureFinding
from bumpwise.usages import top_level_paths


class SignatureError(Exception):
    """willitbreak could not analyze this update."""


def _relative(path: str, root: Path) -> str:
    """Path of a willitbreak reference relative to ``root``.

    willitbreak reports paths relative to the cwd, so a relative path is resolved against it.
    """
    original = Path(path)
    absolute = original if original.is_absolute() else Path.cwd() / original
    try:
        return absolute.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return original.as_posix()


_PARAM_NAME = re.compile(r"parameter '([^']+)'")


def _provably_missing(change, ref) -> bool:
    """For ``new-required``: does this call provably omit the new required parameter?

    willitbreak flags every call, but the parameter's slot is unknown (e.g. 1.4 ``*args``
    became named parameters), so a call passing positional arguments cannot be judged.
    Anything undeterminable is dropped: never a false "cassant". Known limit (documented in
    the README): some real new-required breaks are therefore not reported.
    """
    if not ref.called or ref.positional != 0 or ref.splatted_keywords:
        return False
    match = _PARAM_NAME.search(change.detail)
    if match:
        return match.group(1) not in ref.keywords
    return not ref.keywords


@dataclass(frozen=True)
class SignatureCheck:
    findings: list[SignatureFinding]
    unparsed: tuple[str, ...] = ()  # files willitbreak skipped (e.g. a UTF-8 BOM), relative to root


def check_signatures(
    update: PackageUpdate,
    root: Path,
    *,
    import_name: str | None = None,
    checker: Callable = willitbreak.check,
) -> SignatureCheck:
    try:
        outcome = checker(
            update.name, update.old, update.new, top_level_paths(root), import_name=import_name
        )
        findings = []
        for finding in outcome.breaking:
            change = finding.change
            refs = finding.references
            if change.kind == "new-required":
                refs = [r for r in refs if _provably_missing(change, r)]
            if not refs:
                continue
            locations = tuple(Location(_relative(ref.path, root), ref.lineno) for ref in refs)
            findings.append(SignatureFinding(change.qualname, change.kind, change.detail, locations))
        unparsed = tuple(sorted(_relative(str(path), root) for path, _error in outcome.unparsed))
        return SignatureCheck(findings, unparsed)
    except Exception as e:
        raise SignatureError(f"{type(e).__name__}: {e}") from e
