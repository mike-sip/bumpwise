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
    got = check_signatures(PackageUpdate("pydantic", "1.10.13", "2.5.0"), tmp_path, checker=chk).findings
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
    got = check_signatures(PackageUpdate("p", "1", "2"), tmp_path, checker=fake_checker(outcome)).findings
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
    got = check_signatures(PackageUpdate("urllib3", "1.26.18", "2.2.1"), tmp_path).findings
    assert any(f.kind == "parameter-removed" and Location("client.py", 2) in f.locations for f in got)


def _new_required_outcome(path, **ref_kwargs):
    ref = Reference(qualname="sa.Table", path=path, lineno=4, col=0, called=True, **ref_kwargs)
    change = Change("sa.Table", "new-required", "new required parameter 'name'")
    return Outcome("sa", "1", "2", findings=[Finding(change=change, references=[ref])])


def test_new_required_satisfied_by_positional_call_is_dropped(tmp_path):
    outcome = _new_required_outcome(str(tmp_path / "a.py"), positional=3)
    got = check_signatures(PackageUpdate("sa", "1", "2"), tmp_path, checker=fake_checker(outcome)).findings
    assert got == []


def test_new_required_satisfied_by_keyword_or_splat_is_dropped(tmp_path):
    for kw in ({"keywords": frozenset({"name"})}, {"splatted_keywords": True}, {"positional": None}):
        outcome = _new_required_outcome(str(tmp_path / "a.py"), **kw)
        got = check_signatures(
            PackageUpdate("sa", "1", "2"), tmp_path, checker=fake_checker(outcome)
        ).findings
        assert got == []


def test_new_required_omitted_by_call_is_kept(tmp_path):
    outcome = _new_required_outcome(str(tmp_path / "a.py"), positional=0)
    got = check_signatures(PackageUpdate("sa", "1", "2"), tmp_path, checker=fake_checker(outcome)).findings
    assert [f.symbol for f in got] == ["sa.Table"]


def test_relative_reference_path_is_resolved_against_cwd(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "app").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    ref = Reference(qualname="p.f", path="proj/app/m.py", lineno=7, col=0)
    outcome = Outcome("p", "1", "2", findings=[Finding(Change("p.f", "removed", "d"), [ref])])
    got = check_signatures(PackageUpdate("p", "1", "2"), root, checker=fake_checker(outcome)).findings
    assert got[0].locations == (Location("app/m.py", 7),)


def test_files_willitbreak_could_not_parse_are_reported(tmp_path):
    # e.g. a UTF-8 BOM: willitbreak skips the file, which must not read as "no impact".
    outcome = Outcome(
        package="p", old_version="1", new_version="2", findings=[],
        unparsed=[(str(tmp_path / "app" / "c.py"), "line 1: invalid non-printable character U+FEFF")],
    )
    got = check_signatures(PackageUpdate("p", "1", "2"), tmp_path, checker=fake_checker(outcome))
    assert got.findings == [] and got.unparsed == ("app/c.py",)


@pytest.mark.network
def test_real_willitbreak_analyzes_bom_file(tmp_path):
    source = "from urllib3 import Retry\nr = Retry(total=3, method_whitelist=['GET'])\n"
    (tmp_path / "c.py").write_text(source, encoding="utf-8-sig")  # writes a UTF-8 BOM
    got = check_signatures(PackageUpdate("urllib3", "1.26.18", "2.2.1"), tmp_path)
    assert got.unparsed == ()
    assert any(Location("c.py", 2) in f.locations for f in got.findings)


def test_bom_files_are_rescanned_and_other_failures_kept(tmp_path, monkeypatch):
    from willitbreak.usage import ScanResult

    from bumpwise.signatures import _rescan_bom_files

    monkeypatch.chdir(tmp_path)
    (tmp_path / "bom.py").write_bytes(b"\xef\xbb\xbfimport p\np.f()\n")
    (tmp_path / "bad.py").write_text("def (:\n")
    scan = ScanResult(unparsed=[("bom.py", "U+FEFF"), ("bad.py", "syntax"), ("gone.py", "x")])
    _rescan_bom_files(scan, "p")
    assert scan.unparsed == [("bad.py", "syntax"), ("gone.py", "x")]
    assert [(r.qualname, r.path, r.lineno) for r in scan.references] == [("p.f", "bom.py", 2)]


def _surface(*params):
    from willitbreak import Surface, Symbol
    from willitbreak.surface import Parameter

    symbol = Symbol("sa.Table", "class", tuple(Parameter(n, k, d) for n, k, d in params))
    return Surface("sa", "2", {"sa.Table": symbol})


def test_with_slot_finds_the_positional_slot_or_keyword_only():
    from bumpwise.signatures import _with_slot

    change = Change("sa.Table", "new-required", "new required parameter 'name'")
    surface = _surface(("meta", "positional-or-keyword", False), ("name", "positional-or-keyword", False))
    got = _with_slot(change, surface)
    assert (got.parameter, got.min_positional, got.when_omitted) == ("name", 2, True)
    got = _with_slot(change, _surface(("meta", "positional-or-keyword", False), ("name", "keyword-only", False)))
    assert (got.min_positional, got.when_omitted) == (None, True)
    assert _with_slot(change, _surface()) == change  # unknown parameter: left as is
    other = Change("sa.Table", "removed", "removed")
    assert _with_slot(other, surface) is other


def _slotted_outcome(path, slot, **ref_kwargs):
    ref = Reference(qualname="sa.Table", path=path, lineno=4, col=0, called=True, **ref_kwargs)
    change = Change(
        "sa.Table", "new-required", "new required parameter 'name'",
        parameter="name", min_positional=slot, when_omitted=True,
    )
    return Outcome("sa", "1", "2", findings=[Finding(change=change, references=[ref])])


@pytest.mark.parametrize(
    ("slot", "ref_kwargs", "broken"),
    [
        (2, {"positional": 1}, True),  # one positional argument, the new one is the second
        (2, {"positional": 2}, False),
        (2, {"positional": 1, "keywords": frozenset({"name"})}, False),
        (2, {"positional": None}, False),  # *args splat: unknowable
        (None, {"positional": 3}, True),  # keyword-only: positionals never supply it
        (None, {"positional": 0, "splatted_keywords": True}, False),
    ],
)
def test_new_required_with_known_slot(tmp_path, slot, ref_kwargs, broken):
    outcome = _slotted_outcome(str(tmp_path / "a.py"), slot, **ref_kwargs)
    got = check_signatures(PackageUpdate("sa", "1", "2"), tmp_path, checker=fake_checker(outcome)).findings
    assert bool(got) is broken
