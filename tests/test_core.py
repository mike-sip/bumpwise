import httpx
import pytest
from conftest import FakeLLM
from willitbreak import Change, FetchError, Finding, Outcome, Reference

from bumpwise import core
from bumpwise.changelog import Changelog, ChangelogError, ChangelogSection
from bumpwise.core import run_check
from bumpwise.llm import LLMError
from bumpwise.models import BehaviorStatus, PackageUpdate, Reason, Verdict, verdict

UPDATE = PackageUpdate("yaml", "5.4", "6.0")
CHANGELOG = Changelog([ChangelogSection("6.0", "Something changed")], "test")


def empty_outcome_checker(package, old, new, paths, *, import_name=None):
    return Outcome(package=package, old_version=old, new_version=new, findings=[])


def breaking_checker(tmp_path):
    def checker(package, old, new, paths, *, import_name=None):
        ref = Reference(qualname="yaml.load", path=str(tmp_path / "a.py"), lineno=2, col=0)
        change = Change(qualname="yaml.load", kind="removed", detail="removed")
        return Outcome(
            package=package,
            old_version=old,
            new_version=new,
            findings=[Finding(change=change, references=[ref])],
        )

    return checker


def raising_checker(exc):
    def checker(*a, **k):
        raise exc

    return checker


def fail_fetch(*a, **k):
    raise AssertionError("fetch_changelog must not be called")


@pytest.fixture
def project(tmp_path):
    (tmp_path / "a.py").write_text("import yaml\nyaml.load('')\n")
    return tmp_path


def test_unused_package_listed_not_silent(tmp_path):  # Review Focus 1
    (tmp_path / "a.py").write_text("import yaml\nyaml.safe_load('')\n")
    calls = []
    r = run_check(
        PackageUpdate("yaml-tools", "5.4", "6.0"),
        tmp_path,
        llm=None,
        signature_checker=lambda *a, **k: calls.append(a),
    )
    assert r.used is False and calls == []  # ni willitbreak ni changelog quand rien n'est importé
    r2 = run_check(
        PackageUpdate("yaml-tools", "5.4", "6.0"),
        tmp_path,
        llm=None,
        import_name="yaml",
        signature_checker=empty_outcome_checker,
    )
    assert r2.used is True


def test_empty_index_with_unparsed_files_is_check_not_unused(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "fetch_changelog", fail_fetch)
    for i in range(7):
        (tmp_path / f"bad{i}.py").write_text("def (:\n")
    calls = []
    r = run_check(
        UPDATE, tmp_path, llm=FakeLLM([]), signature_checker=lambda *a, **k: calls.append(a)
    )
    assert r.used is True
    assert calls == []
    assert r.signature_error.key == "unparsable_files"
    assert r.signature_error.detail.startswith("bad0.py, bad1.py")
    assert "bad4.py" in r.signature_error.detail and "bad5.py" not in r.signature_error.detail
    assert r.signature_error.detail.endswith(" …")
    assert verdict(r) == Verdict.CHECK


def test_unparsed_files_list_has_no_ellipsis_when_five_or_fewer(tmp_path):
    (tmp_path / "bad.py").write_text("def (:\n")
    r = run_check(UPDATE, tmp_path, llm=None)
    assert r.signature_error == Reason("unparsable_files", "bad.py")


def test_without_key_behavior_is_no_key(project, monkeypatch):
    monkeypatch.setattr(core, "fetch_changelog", fail_fetch)
    r = run_check(UPDATE, project, llm=None, signature_checker=empty_outcome_checker)
    assert r.used is True
    assert r.behavior_status == BehaviorStatus.NO_KEY
    assert r.behavior == []


def test_changelog_failure_keeps_signatures(project, monkeypatch):  # Review Focus 3
    def boom(*a, **k):
        raise ChangelogError("HTTP 403")

    monkeypatch.setattr(core, "fetch_changelog", boom)
    r = run_check(UPDATE, project, llm=FakeLLM([]), signature_checker=breaking_checker(project))
    assert len(r.signatures) == 1 and r.signatures[0].symbol == "yaml.load"
    assert r.behavior_status == BehaviorStatus.NOT_ANALYZED
    assert "403" in r.behavior_reason.detail
    assert verdict(r) == Verdict.BREAKING


def test_llm_error_marks_not_analyzed(project, monkeypatch):
    # The entry must name a used symbol (yaml.load), otherwise the AI is never called.
    log = Changelog([ChangelogSection("6.0", "- `load` now requires a Loader")], "test")
    monkeypatch.setattr(core, "fetch_changelog", lambda *a, **k: log)
    r = run_check(
        UPDATE, project, llm=FakeLLM([LLMError("x")]), signature_checker=empty_outcome_checker
    )
    assert r.behavior_status == BehaviorStatus.NOT_ANALYZED
    assert r.behavior == []
    assert r.behavior_reason == Reason("invalid_ai_response")


def test_successful_behavior_analysis(project, monkeypatch):
    seen = {}

    def fake_analyze(changelog, index, import_name, llm, **kw):
        seen.update(changelog=changelog, import_name=import_name, llm=llm, usages=index.usages)
        return []

    monkeypatch.setattr(core, "fetch_changelog", lambda *a, **k: CHANGELOG)
    monkeypatch.setattr(core, "analyze_behavior", fake_analyze)
    llm = FakeLLM([])
    r = run_check(UPDATE, project, llm=llm, signature_checker=empty_outcome_checker)
    assert r.behavior_status == BehaviorStatus.ANALYZED
    assert r.behavior_reason is None
    assert seen["changelog"] is CHANGELOG
    assert seen["import_name"] == "yaml"
    assert seen["llm"] is llm


def test_unexpected_behavior_exception_is_contained(project, monkeypatch):
    def boom(*a, **k):
        raise KeyError("x")

    monkeypatch.setattr(core, "fetch_changelog", boom)
    r = run_check(UPDATE, project, llm=FakeLLM([]), signature_checker=empty_outcome_checker)
    assert r.behavior_status == BehaviorStatus.NOT_ANALYZED
    assert r.behavior_reason == Reason("internal_error", "KeyError")


def test_signature_error_recorded(project, monkeypatch):
    monkeypatch.setattr(core, "fetch_changelog", lambda *a, **k: CHANGELOG)
    monkeypatch.setattr(core, "analyze_behavior", lambda *a, **k: [])
    r = run_check(
        UPDATE,
        project,
        llm=FakeLLM([]),
        import_name="yaml",
        signature_checker=raising_checker(FetchError("no network")),
    )
    assert r.signature_error and "FetchError" in r.signature_error.detail
    assert r.signatures == []
    assert r.behavior_status == BehaviorStatus.ANALYZED


def test_unexpected_signature_exception_is_contained(project):
    r = run_check(
        UPDATE,
        project,
        llm=None,
        import_name="yaml",
        signature_checker=raising_checker(ZeroDivisionError()),
    )
    # check_signatures wraps everything into SignatureError, so the message carries the type
    assert r.signature_error is not None and "ZeroDivisionError" in r.signature_error.detail
    assert r.behavior_status == BehaviorStatus.NO_KEY


def test_exception_outside_checker_in_signature_step_is_contained(project, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(core, "check_signatures", boom)
    r = run_check(UPDATE, project, llm=None, import_name="yaml")
    assert r.signature_error == Reason("internal_error", "RuntimeError")


def test_default_import_name_used(tmp_path):
    (tmp_path / "b.py").write_text("import pyyaml_pkg\npyyaml_pkg.f()\n")
    got = {}

    def checker(package, old, new, paths, *, import_name=None):
        got["import_name"] = import_name
        return empty_outcome_checker(package, old, new, paths)

    r = run_check(PackageUpdate("pyyaml-pkg", "1", "2"), tmp_path, llm=None, signature_checker=checker)
    assert r.used is True
    assert got["import_name"] == "pyyaml_pkg"


def test_http_client_closed_only_if_created(project, monkeypatch):
    captured = []

    def fake_fetch(*a, http, **k):
        captured.append(http)
        raise ChangelogError("nope")

    monkeypatch.setattr(core, "fetch_changelog", fake_fetch)

    own = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    run_check(UPDATE, project, llm=FakeLLM([]), http=own, signature_checker=empty_outcome_checker)
    assert captured[0] is own and not own.is_closed
    own.close()

    run_check(UPDATE, project, llm=FakeLLM([]), signature_checker=empty_outcome_checker)
    assert captured[1] is not own and captured[1].is_closed


def test_known_import_name_is_used_by_default(tmp_path):
    (tmp_path / "a.py").write_text("import yaml\nyaml.safe_load('')\n")
    r = run_check(
        PackageUpdate("PyYAML", "5.4", "6.0"),
        tmp_path,
        llm=None,
        signature_checker=empty_outcome_checker,
    )
    assert r.used is True


def test_index_failure_becomes_internal_error_not_exception(tmp_path, monkeypatch):
    def boom(root, import_name):
        raise PermissionError("denied")

    monkeypatch.setattr(core, "index_usages", boom)
    r = run_check(UPDATE, tmp_path, llm=None)
    assert r.used is True
    assert r.signature_error == Reason("internal_error", "PermissionError")


def test_missing_root_does_not_raise(tmp_path):
    r = run_check(UPDATE, tmp_path / "absent", llm=None)
    assert r.used is False


def test_files_skipped_by_willitbreak_make_the_verdict_check(project):
    def checker(package, old, new, paths, *, import_name=None):
        return Outcome(
            package=package, old_version=old, new_version=new, findings=[],
            unparsed=[(str(project / "a.py"), "line 1: invalid non-printable character U+FEFF")],
        )

    r = run_check(UPDATE, project, llm=None, signature_checker=checker)
    assert r.signature_error == Reason("skipped_files", "a.py")
    assert verdict(r) == Verdict.CHECK


def test_language_is_passed_to_the_behavior_analysis(project, monkeypatch):
    seen = {}

    def fake_analyze(changelog, index, import_name, llm, *, language="en"):
        seen["language"] = language
        return []

    monkeypatch.setattr(core, "fetch_changelog", lambda *a, **k: CHANGELOG)
    monkeypatch.setattr(core, "analyze_behavior", fake_analyze)
    run_check(UPDATE, project, llm=FakeLLM([]), signature_checker=empty_outcome_checker, language="fr")
    assert seen["language"] == "fr"
