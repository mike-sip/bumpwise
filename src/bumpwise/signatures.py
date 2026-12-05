"""Adapter around willitbreak: the only module that knows about it."""

from __future__ import annotations

import codecs
import dataclasses
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import willitbreak
from willitbreak.surface import POSITIONAL_ONLY, POSITIONAL_OR_KEYWORD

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


_POSITIONAL = (POSITIONAL_ONLY, POSITIONAL_OR_KEYWORD)


def _with_slot(change, new_surface):
    """For ``new-required``: record the parameter and its positional slot from the new API.

    ``min_positional`` is the number of positional arguments that supply it, None when it
    is keyword-only; ``when_omitted`` marks the slot as known.
    """
    if change.kind != "new-required":
        return change
    symbol = new_surface.get(change.qualname)
    match = _PARAM_NAME.search(change.detail)
    param = symbol.parameter(match.group(1)) if symbol and match else None
    if param is None:
        return change
    slot = None
    if param.kind in _POSITIONAL:
        slot = [p.name for p in symbol.parameters if p.kind in _POSITIONAL].index(param.name) + 1
    return dataclasses.replace(change, parameter=param.name, min_positional=slot, when_omitted=True)


def _rescan_bom_files(scan, package: str) -> None:
    """willitbreak cannot parse a file starting with a UTF-8 BOM: scan those again without it."""
    kept = []
    for display, error in scan.unparsed:
        try:
            data = Path(display).read_bytes()  # display is relative to the cwd, like references
            if not data.startswith(codecs.BOM_UTF8):
                raise ValueError("no BOM")
            source = data.decode("utf-8-sig", errors="replace")
            scan.references.extend(willitbreak.scan_source(source, package, display))
            scan.files_scanned += 1
        except (OSError, ValueError, SyntaxError):
            kept.append((display, error))
    scan.unparsed[:] = kept


def _willitbreak_check(package, old_version, new_version, paths, *, import_name=None):
    """``willitbreak.check``, plus BOM files and the slot of new required parameters."""
    old = willitbreak.fetch_version(package, old_version, import_name=import_name)
    new = willitbreak.fetch_version(package, new_version, import_name=import_name)
    old_surface = willitbreak.read_surface(old.root, old.import_name, old_version)
    new_surface = willitbreak.read_surface(new.root, new.import_name, new_version)
    changes = [_with_slot(c, new_surface) for c in willitbreak.diff_surfaces(old_surface, new_surface)]
    scan = willitbreak.scan_paths([Path(p) for p in paths], old.import_name)
    _rescan_bom_files(scan, old.import_name)
    return willitbreak.assess(package, old_surface, new_surface, changes, scan)


def _provably_missing(change, ref) -> bool:
    """For ``new-required``: does this call provably omit the new required parameter?

    With the parameter's slot known (see ``_with_slot``), a call misses it when it neither
    names it nor passes enough positional arguments. Without it, a call passing positional
    arguments cannot be judged and is dropped: never a false "breaking".
    """
    if not ref.called or ref.splatted_keywords:
        return False
    if change.when_omitted:
        if change.parameter in ref.keywords:
            return False
        if change.min_positional is None:
            return True  # keyword-only: positional arguments cannot supply it
        return ref.positional is not None and ref.positional < change.min_positional
    if ref.positional != 0:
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
    checker: Callable = _willitbreak_check,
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
