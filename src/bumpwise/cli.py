"""Command-line interface."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from bumpwise.core import run_check
from bumpwise.llm import DEFAULT_MODEL, AnthropicLLM
from bumpwise.models import PackageUpdate, Verdict, verdict
from bumpwise.report import render


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bumpwise")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="analyze one package update")
    check.add_argument("package")
    check.add_argument("--from", dest="old", required=True)
    check.add_argument("--to", dest="new", required=True)
    check.add_argument("path", nargs="?", default=".", type=Path)
    check.add_argument("--import-name")
    check.add_argument("--model", default=DEFAULT_MODEL)
    check.add_argument("--fail-on-breaking", action="store_true")
    return parser


def _check(args: argparse.Namespace) -> int:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    llm = AnthropicLLM(api_key, args.model) if api_key else None
    report = run_check(
        PackageUpdate(args.package, args.old, args.new),
        args.path,
        llm=llm,
        import_name=args.import_name,
        github_token=os.environ.get("GITHUB_TOKEN"),
    )
    print(render([report]))
    if args.fail_on_breaking and verdict(report) == Verdict.BREAKING:
        return 2
    return 0


def _force_utf8_stdout() -> None:
    """The comment contains emoji; never fail on a legacy console encoding."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8")
    except (OSError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = _build_parser().parse_args(argv)
    if args.command == "check":
        return _check(args)
    return 1  # unreachable: subcommand is required


if __name__ == "__main__":
    sys.exit(main())
