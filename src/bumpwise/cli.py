"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx

from bumpwise.core import run_check
from bumpwise.detect import FileChange, detect_updates, is_dependency_file
from bumpwise.github import GitHub
from bumpwise.i18n import DEFAULT_LANGUAGE, LANGUAGES, normalize_language
from bumpwise.llm import DEFAULT_MODEL, LLM, AnthropicLLM
from bumpwise.models import (
    PackageReport,
    PackageUpdate,
    Verdict,
    normalize_name,
    overall_verdict,
    verdict,
)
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
    check.add_argument("--language", choices=LANGUAGES, default=DEFAULT_LANGUAGE)
    sub.add_parser("action", help="run as a GitHub Action on a pull request event")
    return parser


def _check(args: argparse.Namespace) -> int:
    if not args.path.is_dir():
        print(f"bumpwise: {args.path} is not a directory", file=sys.stderr)
        return 1
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    llm = AnthropicLLM(api_key, args.model) if api_key else None
    report = run_check(
        PackageUpdate(args.package, args.old, args.new),
        args.path,
        llm=llm,
        import_name=args.import_name,
        github_token=os.environ.get("GITHUB_TOKEN"),
        language=args.language,
    )
    print(render([report], args.language))
    if llm is not None:
        print(llm.usage_line(), file=sys.stderr)
    if args.fail_on_breaking and verdict(report) == Verdict.BREAKING:
        return 2
    return 0


BOT_AUTHORS = frozenset({"dependabot[bot]", "renovate[bot]"})


def parse_import_names(value: str) -> dict[str, str]:
    """`"PyYAML=yaml, beautifulsoup4=bs4"` -> `{"pyyaml": "yaml", ...}`; junk is ignored."""
    names: dict[str, str] = {}
    for entry in value.split(","):
        package, sep, module = (part.strip() for part in entry.partition("="))
        if sep and package and module:
            names[normalize_name(package)] = module
    return names


def run_action(
    env: Mapping[str, str],
    *,
    github: GitHub | None = None,
    llm_factory: Callable[[str, str], LLM] = AnthropicLLM,
    checker: Callable[..., PackageReport] = run_check,
    signature_checker: Callable | None = None,
) -> int:
    """GitHub Action entry point. An internal error is a warning, never a CI failure."""
    client: httpx.Client | None = None
    try:
        token = env.get("INPUT_GITHUB_TOKEN", "")
        if not token:
            print("::warning::bumpwise: missing GitHub token")
            return 0
        pull = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))[
            "pull_request"
        ]
        if pull["user"]["login"] not in BOT_AUTHORS:
            return 0
        if github is None:
            client = httpx.Client(timeout=30)
            github = GitHub(
                token,
                env["GITHUB_REPOSITORY"],
                api_url=env.get("GITHUB_API_URL") or "https://api.github.com",
                client=client,
            )
        number = pull["number"]
        changes = []
        for path in github.pr_files(number):
            if not is_dependency_file(path):
                continue
            old = github.file_at(path, pull["base"]["sha"])
            new = github.file_at(path, pull["head"]["sha"])
            if old is None and new is None:
                print(f"::warning::bumpwise: could not read {path}")
            changes.append(FileChange(path, old, new))
        updates = detect_updates(changes)
        if not updates:
            return 0
        api_key = env.get("INPUT_LLM_API_KEY", "")
        llm = llm_factory(api_key, env.get("INPUT_LLM_MODEL") or DEFAULT_MODEL) if api_key else None
        import_names = parse_import_names(env.get("INPUT_IMPORT_NAMES", ""))
        root = Path(env.get("GITHUB_WORKSPACE") or ".")
        language = normalize_language(env.get("INPUT_LANGUAGE"))
        reports = [
            checker(
                update,
                root,
                llm=llm,
                import_name=import_names.get(normalize_name(update.name)),
                github_token=token,
                language=language,
                **({} if signature_checker is None else {"signature_checker": signature_checker}),
            )
            for update in updates
        ]
        github.upsert_comment(number, render(reports, language))
        if usage_line := getattr(llm, "usage_line", None):
            print(usage_line())
        failing = env.get("INPUT_FAIL_ON_BREAKING", "").lower() == "true"
        return 2 if failing and overall_verdict(reports) == Verdict.BREAKING else 0
    except Exception as e:  # noqa: BLE001 - never fail the user's CI on our own error
        message = " ".join(f"{type(e).__name__}: {e}".split())
        print(f"::warning::bumpwise: {message}")
        return 0
    finally:
        if client is not None:
            client.close()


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
    if args.command == "action":
        return run_action(os.environ)
    return 1  # unreachable: subcommand is required


if __name__ == "__main__":
    sys.exit(main())
