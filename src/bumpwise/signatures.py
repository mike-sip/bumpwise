"""Adapter around willitbreak: the only module that knows about it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import willitbreak

from bumpwise.models import Location, PackageUpdate, SignatureFinding
from bumpwise.usages import top_level_paths


class SignatureError(Exception):
    """willitbreak could not analyze this update."""


def _relative(path: str, root: Path) -> str:
    p = Path(path)
    if p.is_absolute():
        p = p.relative_to(root)
    return p.as_posix()


def check_signatures(
    update: PackageUpdate,
    root: Path,
    *,
    import_name: str | None = None,
    checker: Callable = willitbreak.check,
) -> list[SignatureFinding]:
    try:
        outcome = checker(
            update.name, update.old, update.new, top_level_paths(root), import_name=import_name
        )
        findings = []
        for finding in outcome.breaking:
            if not finding.references:
                continue
            locations = tuple(
                Location(_relative(ref.path, root), ref.lineno) for ref in finding.references
            )
            change = finding.change
            findings.append(SignatureFinding(change.qualname, change.kind, change.detail, locations))
        return findings
    except Exception as e:
        raise SignatureError(f"{type(e).__name__}: {e}") from e
