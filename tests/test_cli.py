from bumpwise import cli
from bumpwise.cli import main
from bumpwise.models import BehaviorStatus, Location, PackageReport, PackageUpdate, SignatureFinding

ARGS = ["check", "pydantic", "--from", "1.10.13", "--to", "2.5.0"]


def breaking_report(update):
    return PackageReport(
        update,
        signatures=[
            SignatureFinding("pydantic.parse_obj", "removed", "removed", (Location("a.py", 3),))
        ],
    )


def test_cli_check_prints_comment_and_exit_codes(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "run_check", lambda update, root, **kw: breaking_report(update))
    assert main([*ARGS, str(tmp_path)]) == 0
    assert "Verdict : ⚠️ cassant" in capsys.readouterr().out
    assert main([*ARGS, str(tmp_path), "--fail-on-breaking"]) == 2


def test_cli_no_breaking_returns_zero_even_with_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "run_check", lambda update, root, **kw: PackageReport(update))
    assert main([*ARGS, str(tmp_path), "--fail-on-breaking"]) == 0


def test_cli_passes_options_and_key(tmp_path, monkeypatch):
    got = {}

    def fake(update, root, **kw):
        got.update(update=update, root=root, **kw)
        return PackageReport(update, behavior_status=BehaviorStatus.NO_KEY)

    monkeypatch.setattr(cli, "run_check", fake)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main([*ARGS, str(tmp_path), "--import-name", "pydantic"]) == 0
    assert got["llm"] is None
    assert got["import_name"] == "pydantic"
    assert got["update"] == PackageUpdate("pydantic", "1.10.13", "2.5.0")
    assert got["root"] == tmp_path

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert main([*ARGS, str(tmp_path), "--model", "claude-x"]) == 0
    assert isinstance(got["llm"], cli.AnthropicLLM)
    assert got["llm"]._model == "claude-x"


def test_cli_path_defaults_to_cwd(tmp_path, monkeypatch):
    got = {}

    def fake(update, root, **kw):
        got["root"] = root
        return PackageReport(update)

    monkeypatch.setattr(cli, "run_check", fake)
    monkeypatch.chdir(tmp_path)
    assert main(ARGS) == 0
    assert got["root"].resolve() == tmp_path.resolve()


def test_cli_output_is_utf8_on_legacy_stdout(tmp_path, monkeypatch):
    import io

    buf = io.BytesIO()
    stream = io.TextIOWrapper(buf, encoding="cp1252")
    monkeypatch.setattr("sys.stdout", stream)
    monkeypatch.setattr(cli, "run_check", lambda update, root, **kw: breaking_report(update))
    assert main([*ARGS, str(tmp_path)]) == 0
    stream.flush()
    assert "Verdict" in buf.getvalue().decode("utf-8")
