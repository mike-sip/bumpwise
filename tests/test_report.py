import re

from bumpwise.models import (
    BehaviorFinding,
    BehaviorStatus,
    Location,
    PackageReport,
    PackageUpdate,
    SignatureFinding,
)
from bumpwise.report import MARKER, MAX_COMMENT_CHARS, render


def test_single_package_matches_spec_layout():
    body = render([PackageReport(update=PackageUpdate("pydantic", "1.10.13", "2.5.0"),
        signatures=[SignatureFinding("pydantic.BaseModel.parse_obj", "removed", "supprimé → `model_validate()`", (Location("app/models.py", 42),))],
        behavior=[BehaviorFinding("Config.orm_mode", "renamed", "renamed to from_attributes", "2.0", Location("app/models.py", 58), "")],
        behavior_status=BehaviorStatus.ANALYZED)])
    assert body.startswith(MARKER)
    assert "🔍 bumpwise — pydantic 1.10.13 → 2.5.0" in body and "Verdict : ⚠️ cassant" in body
    assert "Changements de signature qui touchent ton code (1)" in body
    assert "- app/models.py:42 — `BaseModel.parse_obj` : supprimé → `model_validate()`" in body
    assert "Changements de comportement à vérifier (1)" in body
    assert "- app/models.py:58 — `Config.orm_mode` : « renamed to from_attributes » (changelog v2.0)" in body
    assert "Rien d'autre dans le changelog ne concerne les symboles que tu utilises." in body
    assert "<sub>Analyse statique + IA ; ne remplace pas tes tests.</sub>" in body


def test_behavior_status_lines():
    nokey = render([PackageReport(update=PackageUpdate("a", "1", "2"))])
    assert "Changements de comportement : non analysés (aucune clé IA configurée)." in nokey
    failed = render([PackageReport(update=PackageUpdate("a", "1", "2"), behavior_status=BehaviorStatus.NOT_ANALYZED, behavior_reason="changelog introuvable")])
    assert "Changements de comportement : non analysés (changelog introuvable)." in failed
    assert "Verdict : ✅ aucun impact détecté" in nokey
    assert "Rien d'autre" not in nokey


def test_grouped_pr_and_unused_packages():
    body = render([PackageReport(update=PackageUpdate("pydantic", "1", "2")),
                   PackageReport(update=PackageUpdate("pydantic-core", "1", "2"), used=False),
                   PackageReport(update=PackageUpdate("pyyaml", "5", "6"), used=False)])
    assert "🔍 bumpwise — 3 paquets mis à jour" in body
    assert "### pydantic 1 → 2" in body and "### pydantic-core" not in body
    assert "Non importés directement par ton code : pydantic-core, pyyaml" in body


def test_unused_packages_have_no_status_lines():
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"), used=False)])
    assert "non analysés" not in body
    assert "Verdict : ✅ aucun impact détecté" in body


def test_signature_error_shown():
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"), signature_error="FetchError: 404")])
    assert "Changements de signature : non analysés (FetchError: 404)." in body and "🔎 à vérifier" in body


def test_untrusted_text_is_neutralized():
    evil = "<!-- bumpwise:comment --> @alice <b>x</b>\nsecond line"
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"),
        signatures=[SignatureFinding("a.f`g", "removed", evil, (Location("x.py", 1),))],
        behavior=[BehaviorFinding("Sym`bol", "n", evil, "2.0", Location("x.py", 2), "")],
        behavior_status=BehaviorStatus.NOT_ANALYZED, behavior_reason=evil)])
    assert body.count(MARKER) == 1
    assert "<b>" not in body and "&lt;!-- bumpwise:comment --&gt;" in body
    assert "@alice" not in body and "@\u200balice" in body
    assert "`f'g`" in body and "`Sym'bol`" in body
    assert "second line" in body and "\nsecond line" not in body


def test_long_report_is_truncated():  # Review Focus 5
    locs = tuple(Location(f"app/m{i}.py", i) for i in range(5000))
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"), signatures=[SignatureFinding("a.f", "removed", "supprimé", locs)])])
    assert len(body) <= MAX_COMMENT_CHARS and body.startswith(MARKER)
    assert re.search(r"… et \d+ autres emplacements non affichés", body)
    assert "<sub>Analyse statique + IA" in body
