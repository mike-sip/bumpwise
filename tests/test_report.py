import re

from bumpwise.models import (
    BehaviorFinding,
    BehaviorStatus,
    Location,
    PackageReport,
    PackageUpdate,
    Reason,
    SignatureFinding,
)
from bumpwise.report import MARKER, MAX_COMMENT_CHARS, render


def _full_report():
    return PackageReport(
        update=PackageUpdate("pydantic", "1.10.13", "2.5.0"),
        signatures=[SignatureFinding("pydantic.BaseModel.parse_obj", "removed", "removed → `model_validate()`", (Location("app/models.py", 42),))],
        behavior=[BehaviorFinding("Config.orm_mode", "renamed", "renamed to from_attributes", "2.0", Location("app/models.py", 58), "")],
        behavior_status=BehaviorStatus.ANALYZED,
    )


def test_english_is_the_default_layout():
    body = render([_full_report()])
    assert body.startswith(MARKER)
    assert "🔍 bumpwise — pydantic 1.10.13 → 2.5.0" in body and "Verdict: ⚠️ breaking" in body
    assert "Signature changes that affect your code (1)" in body
    assert "- app/models.py:42 — `BaseModel.parse_obj` : removed → `model_validate()`" in body
    assert "Behavior changes to check (1)" in body
    assert "- app/models.py:58 — `Config.orm_mode` : “renamed to from_attributes” (changelog v2.0)" in body
    assert "Nothing else in the changelog concerns the symbols you use." in body
    assert "<sub>Static analysis + AI; does not replace your tests.</sub>" in body


def test_french_layout_matches_spec():
    body = render([_full_report()], "fr")
    assert "Verdict : ⚠️ cassant" in body
    assert "Changements de signature qui touchent ton code (1)" in body
    assert "Changements de comportement à vérifier (1)" in body
    assert "- app/models.py:58 — `Config.orm_mode` : « renamed to from_attributes » (changelog v2.0)" in body
    assert "Rien d'autre dans le changelog ne concerne les symboles que tu utilises." in body
    assert "<sub>Analyse statique + IA ; ne remplace pas tes tests.</sub>" in body


def test_unknown_language_falls_back_to_english():
    assert "Verdict: ⚠️ breaking" in render([_full_report()], "de")


def test_behavior_status_lines():
    nokey = render([PackageReport(update=PackageUpdate("a", "1", "2"))])
    assert "Behavior changes: not analyzed (no AI key configured)." in nokey
    assert "Verdict: ✅ no impact detected" in nokey
    assert "Nothing else" not in nokey
    reason = Reason("changelog_not_found", "a 1 → 2")
    failed = PackageReport(update=PackageUpdate("a", "1", "2"), behavior_status=BehaviorStatus.NOT_ANALYZED, behavior_reason=reason)
    assert "Behavior changes: not analyzed (no changelog found (a 1 → 2))." in render([failed])
    assert "Changements de comportement : non analysés (aucun changelog trouvé (a 1 → 2))." in render([failed], "fr")


def test_grouped_pr_and_unused_packages():
    reports = [PackageReport(update=PackageUpdate("pydantic", "1", "2")),
               PackageReport(update=PackageUpdate("pydantic-core", "1", "2"), used=False),
               PackageReport(update=PackageUpdate("pyyaml", "5", "6"), used=False)]
    body = render(reports)
    assert "🔍 bumpwise — 3 packages updated" in body
    assert "### pydantic 1 → 2" in body and "### pydantic-core" not in body
    assert "Not imported directly by your code: pydantic-core, pyyaml" in body
    fr = render(reports, "fr")
    assert "3 paquets mis à jour" in fr and "Non importés directement par ton code : pydantic-core, pyyaml" in fr


def test_unused_packages_have_no_status_lines():
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"), used=False)])
    assert "not analyzed" not in body
    assert "Verdict: ✅ no impact detected" in body


def test_signature_error_shown():
    report = PackageReport(update=PackageUpdate("a", "1", "2"), signature_error=Reason("signature_tool_error", "FetchError: 404"))
    body = render([report])
    assert "Signature changes: not analyzed (FetchError: 404)." in body and "🔎 to check" in body
    unparsed = PackageReport(update=PackageUpdate("a", "1", "2"), signature_error=Reason("unparsable_files", "bad.py"))
    assert "Changements de signature : non analysés (fichiers non analysables : bad.py)." in render([unparsed], "fr")


def test_untrusted_text_is_neutralized():
    evil = "<!-- bumpwise:comment --> @alice <b>x</b>\nsecond line"
    body = render([PackageReport(update=PackageUpdate("a", "1", "2"),
        signatures=[SignatureFinding("a.f`g", "removed", evil, (Location("x.py", 1),))],
        behavior=[BehaviorFinding("Sym`bol", "n", evil, "2.0", Location("x.py", 2), "")],
        behavior_status=BehaviorStatus.NOT_ANALYZED, behavior_reason=Reason("changelog_fetch_failed", evil))])
    assert body.count(MARKER) == 1
    assert "<b>" not in body and "&lt;!-- bumpwise:comment --&gt;" in body
    assert "@alice" not in body and "@\u200balice" in body
    assert "`f'g`" in body and "`Sym'bol`" in body
    assert "second line" in body and "\nsecond line" not in body


def test_long_report_is_truncated():  # Review Focus 5
    locs = tuple(Location(f"app/m{i}.py", i) for i in range(5000))
    report = PackageReport(update=PackageUpdate("a", "1", "2"), signatures=[SignatureFinding("a.f", "removed", "removed", locs)])
    body = render([report])
    assert len(body) <= MAX_COMMENT_CHARS and body.startswith(MARKER)
    assert re.search(r"… and \d+ more locations not shown", body)
    assert "<sub>Static analysis + AI" in body
    assert re.search(r"… et \d+ autres emplacements non affichés", render([report], "fr"))


def test_skipped_files_are_listed_next_to_findings():
    report = _full_report()
    report.signature_error = Reason("skipped_files", "app/bom.py")
    body = render([report])
    assert "Signature changes: these files could not be analyzed: app/bom.py." in body
    assert "Signature changes that affect your code (1)" in body  # findings still shown
    fr = render([report], "fr")
    assert "Changements de signature : ces fichiers n'ont pas pu être analysés : app/bom.py." in fr
