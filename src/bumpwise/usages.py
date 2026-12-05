"""Locating the user's own source code."""

from __future__ import annotations

import ast
import re
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from bumpwise.models import Location, normalize_name

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "env",
        ".tox",
        ".nox",
        "node_modules",
        "site-packages",
        "build",
        "dist",
        "__pycache__",
    }
)


def top_level_paths(root: Path) -> list[Path]:
    """Direct children of ``root``, minus excluded or dot-prefixed directories; sorted."""
    return sorted(
        child
        for child in root.iterdir()
        if not (
            child.is_dir()
            and (child.is_symlink() or child.name in EXCLUDED_DIRS or child.name.startswith("."))
        )
    )


SNIPPET_RADIUS = 3


@dataclass(frozen=True)
class Usage:
    qualname: str
    location: Location
    snippet: str


@dataclass
class UsageIndex:
    usages: list[Usage] = field(default_factory=list)
    unparsed: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.usages


_KNOWN_IMPORT_NAMES: dict[str, str] = {
    "pyyaml": "yaml",
    "pillow": "PIL",
    "beautifulsoup4": "bs4",
    "python-dateutil": "dateutil",
    "scikit-learn": "sklearn",
    "pyjwt": "jwt",
    "python-dotenv": "dotenv",
    "protobuf": "google.protobuf",
    "opencv-python": "cv2",
    "opencv-python-headless": "cv2",
    "ruamel-yaml": "ruamel.yaml",
    "attrs": "attr",
    "msgpack-python": "msgpack",
    "pymupdf": "fitz",
    "pyserial": "serial",
    "python-magic": "magic",
}


def default_import_name(dist_name: str) -> str:
    normalized = normalize_name(dist_name)
    return _KNOWN_IMPORT_NAMES.get(normalized, normalized.replace("-", "_"))


def iter_python_files(root: Path) -> Iterator[Path]:
    """All ``*.py`` files under ``root``, skipping excluded or dot-prefixed directories; sorted."""
    found: list[Path] = []
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            children = list(current.iterdir())
        except OSError:
            continue  # unreadable directory: skipped
        for child in children:
            if child.is_dir():
                if (
                    not child.is_symlink()
                    and child.name not in EXCLUDED_DIRS
                    and not child.name.startswith(".")
                ):
                    stack.append(child)
            elif child.suffix == ".py":
                found.append(child)
    yield from sorted(found)


def _read_source(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        encoding, _ = tokenize.detect_encoding(iter([data]).__next__)
        return data.decode(encoding)
    except (SyntaxError, UnicodeDecodeError, LookupError):
        return data.decode("latin-1")


def _is_target(module: str, import_name: str) -> bool:
    return module == import_name or module.startswith(import_name + ".")


# Qualname component standing for an object of the package whose class is unknown,
# e.g. what `pandas.read_csv(...)` returns: `pandas.*.append`.
UNKNOWN_CLASS = "*"


def _looks_like_class(qualname: str) -> bool:
    return qualname.rsplit(".", 1)[-1][:1].isupper()


def _bindings(node: ast.AST) -> Iterator[tuple[str, ast.expr]]:
    """(name, value) pairs bound by an assignment or a `with ... as name`."""
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name):
                yield target.id, node.value
    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
        yield node.target.id, node.value
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name):
                yield item.optional_vars.id, item.context_expr


class _Visitor(ast.NodeVisitor):
    def __init__(self, import_name: str, rel_path: str, lines: list[str]) -> None:
        self.import_name = import_name
        self.rel_path = rel_path
        self.lines = lines
        self.aliases: dict[str, str] = {}
        # Variables holding an object of the package: class qualname, or UNKNOWN_CLASS.
        self.instances: dict[str, str] = {}
        self.usages: list[Usage] = []

    def _add(self, qualname: str, line: int) -> None:
        start = max(1, line - SNIPPET_RADIUS)
        snippet = "\n".join(self.lines[start - 1 : line + SNIPPET_RADIUS])
        self.usages.append(Usage(qualname, Location(self.rel_path, line), snippet))

    def _resolve(self, node: ast.expr) -> str | None:
        """Qualified name of a Name/Attribute chain rooted at an aliased name."""
        parts: list[str] = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name) and node.id in self.aliases:
            return ".".join([self.aliases[node.id], *reversed(parts)])
        return None

    def bind_imports(self, tree: ast.AST) -> None:
        """Bind every alias first, so a use above its import (in a function) still resolves."""
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.visit_Import(node)
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and _is_target(node.module, self.import_name)
            ):
                for alias in node.names:
                    if alias.name != "*":
                        self.aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

    def _origin(self, node: ast.expr) -> str | None:
        """Class of the package object `node` evaluates to: a qualname, UNKNOWN_CLASS or None."""
        if isinstance(node, ast.Name):
            return self.instances.get(node.id)
        if not isinstance(node, ast.Call):
            return None
        qualname = self._resolve(node.func)
        if qualname is not None:  # pd.DataFrame(...) is a DataFrame; pd.read_csv(...) unknown
            return qualname if _looks_like_class(qualname) else UNKNOWN_CLASS
        if isinstance(node.func, ast.Attribute) and self._origin(node.func.value) is not None:
            return UNKNOWN_CLASS  # df.dropna(), engine.connect()
        if isinstance(node.func, ast.Name) and node.func.id in self.instances:
            return UNKNOWN_CLASS  # Session = sessionmaker(); Session()
        return None

    def bind_instances(self, tree: ast.AST) -> None:
        """Variables assigned an object of the package, e.g. `df = pd.read_csv(...)`.

        Repeated until stable, so `conn` in `with engine.connect() as conn` is found
        whatever the order of the statements.
        """
        # shortcut: one binding per name for the whole file, scopes ignored; a name reused
        # for something else can add a usage, which the AI judgement then filters out.
        # Upgrade to per-scope binding if that proves noisy.
        bindings = [b for node in ast.walk(tree) for b in _bindings(node)]
        changed = True
        while changed:
            changed = False
            for name, value in bindings:
                if name in self.instances or name in self.aliases:
                    continue
                origin = self._origin(value)
                if origin is not None:
                    self.instances[name] = origin
                    changed = True

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            if not _is_target(alias.name, self.import_name):
                continue
            if alias.asname:
                self.aliases[alias.asname] = alias.name
            else:
                top = alias.name.split(".")[0]
                self.aliases[top] = top

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level != 0 or not node.module or not _is_target(node.module, self.import_name):
            return
        for alias in node.names:
            if alias.name == "*":
                # Names are unknown, but the package is used: never report it "not imported".
                self._add(node.module, node.lineno)
                continue
            qualname = f"{node.module}.{alias.name}"
            self.aliases[alias.asname or alias.name] = qualname
            self._add(qualname, node.lineno)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        qualname = self._resolve(node)
        if qualname is not None:
            self._add(qualname, node.lineno)
            return
        origin = self._origin(node.value)
        if origin is not None:  # df.append(...): a method of a package object
            owner = f"{self.import_name}.{UNKNOWN_CLASS}" if origin == UNKNOWN_CLASS else origin
            self._add(f"{owner}.{node.attr}", node.lineno)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load) and node.id in self.aliases:
            self._add(self.aliases[node.id], node.lineno)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for base in node.bases:
            if isinstance(base, ast.Subscript):  # class M(BaseModel[int])
                base = base.value
            qualname = self._resolve(base)
            if qualname is not None:
                self._record_class_body(node, qualname)
        self.generic_visit(node)

    def _record_class_body(self, node: ast.ClassDef, prefix: str) -> None:
        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        self._add(f"{prefix}.{target.id}", stmt.lineno)
            elif isinstance(stmt, ast.ClassDef):
                self._record_class_body(stmt, f"{prefix}.{stmt.name}")


def index_usages(root: Path, import_name: str) -> UsageIndex:
    index = UsageIndex()
    for path in iter_python_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            text = _read_source(path)
            tree = ast.parse(text)
        except (SyntaxError, UnicodeDecodeError, ValueError, OSError, RecursionError):
            index.unparsed.append(rel)
            continue
        # Split like the tokenizer does: str.splitlines() also breaks on \f, \v, \x1c...
        # which would shift snippets away from ast line numbers.
        visitor = _Visitor(import_name, rel, re.split(r"\r\n|\r|\n", text))
        visitor.bind_imports(tree)
        visitor.bind_instances(tree)
        visitor.visit(tree)
        index.usages.extend(visitor.usages)
    return index
