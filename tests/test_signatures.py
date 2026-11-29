import pytest
from willitbreak import Change, FetchError, Finding, Outcome, Reference

from bumpwise.models import Location, PackageUpdate, SignatureFinding
from bumpwise.signatures import SignatureError, check_signatures


def fake_checker(outcome=None, exc=None):
    calls = []

    def checker(package, old, new, paths, *, import_name=None):
        calls.append((package, old, new, list(paths), import_name))
        if exc:
            raise exc
        return outcome

    checker.calls = calls
    return checker


def test_maps_breaking_findings_with_relative_paths(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / ".venv").mkdir()
    (tmp_path / "main.py").write_text("")
    ref = Reference(
        qualname="pydantic.BaseModel.parse_obj",
        path=str(tmp_path / "app" / "models.py"),
        lineno=42,
        col=4,
    )
    change = Change(qualname="pydantic.BaseModel.parse_obj", kind="removed", detail="removed")
    outcome = Outcome(
        package="pydantic",
        old_version="1.10.13",
        new_version="2.5.0",
        findings=[
            Finding(change=change, references=[ref]),
            Finding(change=Change("pydantic.x", "removed", "d"), references=[]),
        ],
    )
    chk = fake_checker(outcome)
    got = check_signatures(PackageUpdate("pydantic", "1.10.13", "2.5.0"), tmp_path, checker=chk)
    assert got == [
        SignatureFinding(
            "pydantic.BaseModel.parse_obj", "removed", "removed", (Location("app/models.py", 42),)
        )
    ]
    assert chk.calls[0][3] == [tmp_path / "app", tmp_path / "main.py"]  # .venv exclu


def test_non_breaking_findings_are_ignored(tmp_path):
    ref = Reference(qualname="p.f", path=str(tmp_path / "a.py"), lineno=1, col=0)
    change = Change("p.f", "deprecated", "d", severity="warning")
    outcome = Outcome("p", "1", "2", findings=[Finding(change=change, references=[ref])])
    got = check_signatures(PackageUpdate("p", "1", "2"), tmp_path, checker=fake_checker(outcome))
    assert got == []


def test_fetch_error_becomes_signature_error(tmp_path):
    chk = fake_checker(exc=FetchError("404"))
    with pytest.raises(SignatureError):
        check_signatures(PackageUpdate("x", "1", "2"), tmp_path, checker=chk)


def test_other_exception_becomes_signature_error(tmp_path):
    chk = fake_checker(exc=ValueError("boom"))
    with pytest.raises(SignatureError, match="ValueError: boom"):
        check_signatures(PackageUpdate("x", "1", "2"), tmp_path, checker=chk)


@pytest.mark.network
def test_real_willitbreak_urllib3(tmp_path):
    (tmp_path / "client.py").write_text(
        "from urllib3 import Retry\nr = Retry(total=3, method_whitelist=['GET'])\n"
    )
    got = check_signatures(PackageUpdate("urllib3", "1.26.18", "2.2.1"), tmp_path)
    assert any(f.kind == "parameter-removed" and Location("client.py", 2) in f.locations for f in got)
