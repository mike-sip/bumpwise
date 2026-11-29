"""Turn dependency file diffs into package updates."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath

from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

from bumpwise.models import PackageUpdate, normalize_name

_REQUIREMENTS_RE = re.compile(r"^requirements.*\.txt$")
_EXACT_NAMES = {"pyproject.toml", "poetry.lock", "uv.lock", "Pipfile.lock"}
_LOCK_NAMES = {"poetry.lock", "uv.lock", "Pipfile.lock"}
_COMMENT_RE = re.compile(r"(^|\s)#.*$")
_POETRY_VERSION_RE = re.compile(r"\d+(?:\.\d+)*[^,\s|]*")


@dataclass(frozen=True)
class FileChange:
    path: str
    old: str | None
    new: str | None


def _parts(path: str) -> tuple[str, str | None]:
    p = PurePosixPath(path.replace("\\", "/"))
    return p.name, (p.parent.name or None)


def is_dependency_file(path: str) -> bool:
    name, parent = _parts(path)
    if _REQUIREMENTS_RE.match(name) or name in _EXACT_NAMES:
        return True
    return name.endswith(".txt") and parent == "requirements"


def _is_lock(path: str) -> bool:
    return _parts(path)[0] in _LOCK_NAMES


def _requirement_version(line: str) -> tuple[str, str] | None:
    try:
        req = Requirement(line)
    except InvalidRequirement:
        return None
    if req.url:
        return None
    by_op = {spec.operator: spec.version for spec in req.specifier}
    for ops in (("==", "==="), ("~=",), (">=",)):
        for op in ops:
            if op in by_op:
                return normalize_name(req.name), by_op[op]
    return None


def _parse_requirement_lines(lines: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        found = _requirement_version(line)
        if found:
            result[found[0]] = found[1]
    return result


def _parse_requirements_txt(text: str) -> dict[str, str]:
    joined = re.sub(r"\\\r?\n", " ", text)
    lines = []
    for raw in joined.splitlines():
        if raw.lstrip().startswith("-"):
            continue
        raw = _COMMENT_RE.sub("", raw)
        tokens = [t for t in raw.split() if not t.startswith("--")]
        lines.append(" ".join(tokens))
    return _parse_requirement_lines(lines)


def _poetry_version(spec: object) -> str | None:
    if isinstance(spec, list) and spec:
        spec = spec[0]
    if isinstance(spec, dict):
        spec = spec.get("version")
    if not isinstance(spec, str):
        return None
    match = _POETRY_VERSION_RE.search(spec.lstrip("^~>=<! "))
    return match.group(0) if match else None


def _parse_poetry_table(table: object) -> dict[str, str]:
    result: dict[str, str] = {}
    if not isinstance(table, dict):
        return result
    for name, spec in table.items():
        if normalize_name(name) == "python":
            continue
        version = _poetry_version(spec)
        if version:
            result[normalize_name(name)] = version
    return result


def _strings(value: object) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _parse_pyproject(text: str) -> dict[str, str]:
    data = tomllib.loads(text)
    lines: list[str] = []
    project = data.get("project", {})
    lines += _strings(project.get("dependencies"))
    for group in project.get("optional-dependencies", {}).values():
        lines += _strings(group)
    for group in data.get("dependency-groups", {}).values():
        lines += _strings(group)
    result = _parse_requirement_lines(lines)
    poetry = data.get("tool", {}).get("poetry", {})
    result.update(_parse_poetry_table(poetry.get("dependencies")))
    result.update(_parse_poetry_table(poetry.get("dev-dependencies")))
    for group in poetry.get("group", {}).values():
        if isinstance(group, dict):
            result.update(_parse_poetry_table(group.get("dependencies")))
    return result


def _parse_toml_lock(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for pkg in tomllib.loads(text).get("package", []):
        name, version = pkg.get("name"), pkg.get("version")
        if isinstance(name, str) and isinstance(version, str):
            key = normalize_name(name)
            # A lock may hold several versions of one package (per Python version or
            # marker); compare the highest one on both sides.
            if key not in result or _version_key(version) > _version_key(result[key]):
                result[key] = version
    return result


def _version_key(version: str) -> tuple[int, Version | str]:
    try:
        return (1, Version(version))
    except InvalidVersion:
        return (0, version)


def _parse_pipfile_lock(text: str) -> dict[str, str]:
    data = json.loads(text)
    result: dict[str, str] = {}
    for section in ("default", "develop"):
        for name, info in data.get(section, {}).items():
            version = info.get("version") if isinstance(info, dict) else None
            if isinstance(version, str) and version.startswith("=="):
                result[normalize_name(name)] = version.lstrip("=")
    return result


def parse_versions(path: str, text: str) -> dict[str, str]:
    """Map normalized package name to version; empty when the file cannot be parsed."""
    name, _ = _parts(path)
    try:
        if name == "pyproject.toml":
            return _parse_pyproject(text)
        if name in ("poetry.lock", "uv.lock"):
            return _parse_toml_lock(text)
        if name == "Pipfile.lock":
            return _parse_pipfile_lock(text)
        return _parse_requirements_txt(text)
    except (tomllib.TOMLDecodeError, json.JSONDecodeError, AttributeError, TypeError):
        return {}


def _changed(old: str, new: str) -> bool:
    """True only for an upgrade: a downgrade is not analyzed."""
    try:
        return Version(new) > Version(old)
    except InvalidVersion:
        return False


def detect_updates(changes: list[FileChange]) -> list[PackageUpdate]:
    candidates: list[tuple[bool, PackageUpdate]] = []
    locked: set[str] = set()  # names pinned by a lock file of this diff
    for change in changes:
        if change.old is None or change.new is None or not is_dependency_file(change.path):
            continue
        old = parse_versions(change.path, change.old)
        new = parse_versions(change.path, change.new)
        lock = _is_lock(change.path)
        if lock:
            locked.update(new)
        for name, old_version in old.items():
            new_version = new.get(name)
            if new_version is not None and _changed(old_version, new_version):
                candidates.append((lock, PackageUpdate(name, old_version, new_version)))
    updates = {u for is_lock, u in candidates if is_lock or u.name not in locked}
    return sorted(updates, key=lambda u: (u.name, u.old, u.new))
