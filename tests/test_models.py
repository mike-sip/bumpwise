from bumpwise.models import (
    BehaviorFinding,
    Location,
    PackageReport,
    PackageUpdate,
    SignatureFinding,
    Verdict,
    normalize_name,
    overall_verdict,
    verdict,
)


def _report(**kw):
    return PackageReport(update=PackageUpdate("pydantic", "1.10.13", "2.5.0"), **kw)


SIG = SignatureFinding("BaseModel.parse_obj", "removed", "supprimé", (Location("app/models.py", 42),))
BEH = BehaviorFinding(
    "Config.orm_mode", "renamed", "renamed to from_attributes", "2.0", Location("app/models.py", 58), ""
)


def test_normalize_name():
    assert normalize_name("Pydantic_Core") == "pydantic-core"
    assert normalize_name("zope.interface") == "zope-interface"


def test_verdict_rules():
    assert verdict(_report()) is Verdict.NO_IMPACT
    assert verdict(_report(signatures=[SIG])) is Verdict.BREAKING
    assert verdict(_report(behavior=[BEH])) is Verdict.CHECK
    assert verdict(_report(signature_error="FetchError: 404")) is Verdict.CHECK
    assert verdict(_report(used=False)) is Verdict.NO_IMPACT


def test_overall_verdict_is_worst():
    assert overall_verdict([]) is Verdict.NO_IMPACT
    assert (
        overall_verdict([_report(), _report(behavior=[BEH]), _report(signatures=[SIG])])
        is Verdict.BREAKING
    )


def test_verdict_labels():
    assert Verdict.BREAKING.label == "cassant" and Verdict.CHECK.label == "à vérifier"
    assert Verdict.NO_IMPACT.label == "aucun impact détecté"
    assert Verdict.CHECK.emoji == "🔎" and Verdict.BREAKING.emoji == "⚠️"
