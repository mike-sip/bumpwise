"""Locating the user's own source code."""

from __future__ import annotations

from pathlib import Path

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
            child.is_dir() and (child.name in EXCLUDED_DIRS or child.name.startswith("."))
        )
    )
