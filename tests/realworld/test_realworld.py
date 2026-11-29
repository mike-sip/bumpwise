"""Real-world upgrade suite. Sample projects under */project/ are data, not tests.

Guards: (1) no false alarm on any case (pydantic, sqlalchemy, requests, urllib3): every
signature finding must be listed in `allowed`; (2) positive detection on urllib3, where
`Retry(method_whitelist=...)` (removed in urllib3 2.0 for `allowed_methods`) must be found.

Known gaps (not detected, so not in `required`): pydantic `parse_obj` / `Field(regex=)` still
exist in v2 and `Config.orm_mode` is behavior; sqlalchemy `engine.execute` / `select([..])`
are method calls on instances; `new-required` parameters are only reported when a call clearly
omits them. Behavior checks need ANTHROPIC_API_KEY and are skipped without it.
"""

from __future__ import annotations

import os
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest

from bumpwise.core import run_check
from bumpwise.llm import AnthropicLLM
from bumpwise.models import PackageUpdate
from bumpwise.usages import default_import_name

HERE = Path(__file__).parent
CASE_DIRS = sorted(p for p in HERE.iterdir() if (p / "expected.toml").is_file())

Triples = set[tuple[str, str, int]]


@dataclass(frozen=True)
class Case:
    update: PackageUpdate
    project: Path
    sig_required: Triples
    sig_allowed: Triples
    beh_allowed: Triples


def _triples(rows: list) -> Triples:
    return {(s, p, int(n)) for s, p, n in rows}


@pytest.fixture(params=CASE_DIRS, ids=lambda p: p.name)
def case(request) -> Case:
    d: Path = request.param
    data = tomllib.loads((d / "expected.toml").read_text(encoding="utf-8"))
    return Case(
        update=PackageUpdate(data["package"], data["old"], data["new"]),
        project=d / "project",
        sig_required=_triples(data["signatures"]["required"]),
        sig_allowed=_triples(data["signatures"]["allowed"]),
        beh_allowed=_triples(data["behavior"]["allowed"]),
    )


def strip_pkg(symbol: str, import_name: str) -> str:
    return symbol.removeprefix(f"{import_name}.")


@pytest.mark.network
def test_signatures_no_false_alarm(case):
    start = time.monotonic()
    r = run_check(case.update, case.project, llm=None)
    print(f"\n[{case.update.name}] run_check: {time.monotonic() - start:.1f}s")
    name = default_import_name(case.update.name)
    found = {(strip_pkg(f.symbol, name), l.path, l.line) for f in r.signatures for l in f.locations}
    print(f"[{case.update.name}] signature_error={r.signature_error} found={sorted(found)}")
    assert r.signature_error is None
    assert found - case.sig_allowed == set(), f"fausses alertes : {found - case.sig_allowed}"
    assert case.sig_required <= found


@pytest.mark.network
@pytest.mark.llm
@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="clé IA absente")
def test_behavior_no_false_alarm(case):
    start = time.monotonic()
    r = run_check(case.update, case.project, llm=AnthropicLLM(os.environ["ANTHROPIC_API_KEY"]))
    print(f"\n[{case.update.name}] run_check+llm: {time.monotonic() - start:.1f}s")
    found = {(f.symbol, f.location.path, f.location.line) for f in r.behavior}
    print(f"[{case.update.name}] behavior={sorted(found)} status={r.behavior_status}")
    assert found - case.beh_allowed == set(), f"fausses alertes : {found - case.beh_allowed}"
