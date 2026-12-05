import json
from types import SimpleNamespace

import httpx

from bumpwise import cli
from bumpwise.cli import main, parse_import_names, run_action
from bumpwise.github import GitHub
from bumpwise.models import BehaviorStatus, Location, PackageReport, PackageUpdate, SignatureFinding
from bumpwise.report import MARKER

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
    assert "Verdict: ⚠️ breaking" in capsys.readouterr().out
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
    assert got["llm"].model == "claude-x"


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


# --- bumpwise action ---------------------------------------------------------


class FakeGitHub:
    def __init__(self, files, contents=None, fail=False):
        self.files = files
        self.contents = contents or {}
        self.fail = fail
        self.calls = []
        self.upserts = []

    def pr_files(self, number):
        self.calls.append(("pr_files", number))
        if self.fail:
            raise httpx.HTTPError("boom 500")
        return self.files

    def file_at(self, path, ref):
        self.calls.append(("file_at", path, ref))
        return self.contents.get((path, ref))

    def upsert_comment(self, number, body):
        self.upserts.append((number, body))


def env_for(tmp_path, author="dependabot[bot]", **extra):
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps(
            {
                "pull_request": {
                    "number": 7,
                    "user": {"login": author},
                    "base": {"sha": "BASE"},
                    "head": {"sha": "HEAD"},
                }
            }
        ),
        encoding="utf-8",
    )
    return {
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_WORKSPACE": str(tmp_path),
        "INPUT_GITHUB_TOKEN": "tok",
        **extra,
    }


def pydantic_gh():
    return FakeGitHub(
        ["requirements.txt"],
        {
            ("requirements.txt", "BASE"): "pydantic==1.10.13\n",
            ("requirements.txt", "HEAD"): "pydantic==2.5.0\n",
        },
    )


def test_parse_import_names():
    assert parse_import_names("PyYAML=yaml, beautifulsoup4 = bs4, junk") == {
        "pyyaml": "yaml",
        "beautifulsoup4": "bs4",
    }


def test_action_silent_for_human_pr(tmp_path):
    gh = FakeGitHub(["requirements.txt"])
    assert run_action(env_for(tmp_path, author="alice"), github=gh) == 0
    assert gh.calls == [] and gh.upserts == []


def test_action_silent_without_python_updates(tmp_path):
    gh = FakeGitHub(["package.json"])
    assert run_action(env_for(tmp_path), github=gh) == 0
    assert gh.upserts == []


def test_action_posts_one_comment_and_exit_codes(tmp_path):
    seen = []

    def checker(update, root, **kw):
        seen.append((update, root, kw))
        return breaking_report(update)

    gh = pydantic_gh()
    assert run_action(env_for(tmp_path), github=gh, checker=checker) == 0
    assert len(gh.upserts) == 1
    number, body = gh.upserts[0]
    assert number == 7 and body.startswith(MARKER)
    update, root, kw = seen[0]
    assert (update.name, update.old, update.new) == ("pydantic", "1.10.13", "2.5.0")
    assert root == tmp_path
    assert kw["llm"] is None and kw["github_token"] == "tok"

    gh = pydantic_gh()
    env = env_for(tmp_path, INPUT_FAIL_ON_BREAKING="true")
    assert run_action(env, github=gh, checker=checker) == 2
    assert len(gh.upserts) == 1


def test_action_llm_factory_and_import_names(tmp_path):
    made, seen = [], []

    def factory(key, model):
        made.append((key, model))
        return "LLM"

    def checker(update, root, **kw):
        seen.append(kw)
        return PackageReport(update)

    env = env_for(
        tmp_path,
        INPUT_LLM_API_KEY="k",
        INPUT_LLM_MODEL="m1",
        INPUT_IMPORT_NAMES="Pydantic=pyd",
    )
    assert run_action(env, github=pydantic_gh(), llm_factory=factory, checker=checker) == 0
    assert made == [("k", "m1")]
    assert seen[0]["llm"] == "LLM" and seen[0]["import_name"] == "pyd"

    made.clear()
    env = env_for(tmp_path, INPUT_LLM_API_KEY="k", INPUT_LLM_MODEL="")
    run_action(env, github=pydantic_gh(), llm_factory=factory, checker=checker)
    assert made == [("k", cli.DEFAULT_MODEL)]


def test_action_prints_ai_usage_in_logs(tmp_path, capsys):
    llm = SimpleNamespace(usage_line=lambda: "bumpwise: AI usage 1 input + 2 output tokens")
    env = env_for(tmp_path, INPUT_LLM_API_KEY="k")
    run_action(
        env, github=pydantic_gh(), llm_factory=lambda k, m: llm,
        checker=lambda update, root, **kw: PackageReport(update),
    )
    assert "AI usage 1 input + 2 output tokens" in capsys.readouterr().out


def test_action_internal_error_never_fails_ci(tmp_path, capsys):
    gh = FakeGitHub([], fail=True)
    env = env_for(tmp_path, INPUT_FAIL_ON_BREAKING="true")
    assert run_action(env, github=gh) == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "boom 500" in out


def test_action_missing_token_warns(tmp_path, capsys):
    env = env_for(tmp_path)
    env["INPUT_GITHUB_TOKEN"] = ""
    assert run_action(env) == 0
    assert "::warning::bumpwise: missing GitHub token" in capsys.readouterr().out


def test_action_wired_in_main(monkeypatch):
    got = []
    monkeypatch.setattr(cli, "run_action", lambda env: got.append(env) or 0)
    assert main(["action"]) == 0
    assert len(got) == 1


def test_action_builds_client_with_default_api_url(tmp_path, monkeypatch):
    made = {}

    def fake_github(token, repo, *, api_url, client):
        made.update(token=token, repo=repo, api_url=api_url)
        assert isinstance(client, httpx.Client)
        return pydantic_gh()

    monkeypatch.setattr(cli, "GitHub", fake_github)
    env = env_for(tmp_path, GITHUB_API_URL="")
    assert run_action(env, checker=lambda u, r, **kw: PackageReport(u)) == 0
    assert made == {"token": "tok", "repo": "o/r", "api_url": "https://api.github.com"}


def test_check_rejects_missing_or_non_directory_path(tmp_path, capsys):
    assert main([*ARGS, str(tmp_path / "absent")]) == 1
    assert "absent" in capsys.readouterr().err
    afile = tmp_path / "f.txt"
    afile.write_text("x")
    assert main([*ARGS, str(afile)]) == 1


def test_action_warns_when_dependency_file_unreadable(tmp_path, capsys):
    gh = FakeGitHub(["requirements.txt", "README.md"])
    assert run_action(env_for(tmp_path), github=gh) == 0
    out = capsys.readouterr().out
    assert "::warning::bumpwise: could not read requirements.txt" in out
    assert "README.md" not in out


def test_action_warning_is_single_line(tmp_path, capsys):
    class Multiline(FakeGitHub):
        def pr_files(self, number):
            raise RuntimeError("line one\nline two\n::error::injected")

    assert run_action(env_for(tmp_path), github=Multiline([])) == 0
    out = capsys.readouterr().out.strip()
    assert out == "::warning::bumpwise: RuntimeError: line one line two ::error::injected"


def test_action_end_to_end_with_real_pipeline(tmp_path):
    from willitbreak import Change, Finding, Outcome, Reference

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "models.py").write_text(
        "from pydantic import BaseModel\n\nBaseModel.parse_obj({})\n", encoding="utf-8"
    )

    def signature_checker(package, old, new, paths, *, import_name=None):
        ref = Reference(
            qualname="pydantic.BaseModel.parse_obj",
            path=str(tmp_path / "app" / "models.py"),
            lineno=3,
            col=0,
        )
        change = Change("pydantic.BaseModel.parse_obj", "removed", "removed")
        return Outcome(package, old, new, findings=[Finding(change=change, references=[ref])])

    posts = []

    def handler(request):
        path = request.url.path
        if path == "/repos/o/r/pulls/7/files":
            return httpx.Response(200, json=[{"filename": "requirements.txt"}])
        if path == "/repos/o/r/contents/requirements.txt":
            old = request.url.params["ref"] == "BASE"
            return httpx.Response(200, text="pydantic==1.10.13\n" if old else "pydantic==2.5.0\n")
        if path == "/repos/o/r/issues/7/comments" and request.method == "GET":
            return httpx.Response(200, json=[])
        if path == "/repos/o/r/issues/7/comments" and request.method == "POST":
            posts.append(json.loads(request.content)["body"])
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})

    gh = GitHub("tok", "o/r", client=httpx.Client(transport=httpx.MockTransport(handler)))
    code = run_action(env_for(tmp_path), github=gh, signature_checker=signature_checker)
    assert code == 0
    assert len(posts) == 1
    assert posts[0].startswith(MARKER)
    assert "app/models.py:3" in posts[0]
    assert "BaseModel.parse_obj" in posts[0]
    assert "breaking" in posts[0]


def test_cli_language_option(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "run_check", lambda update, root, **kw: breaking_report(update))
    assert main([*ARGS, str(tmp_path), "--language", "fr"]) == 0
    assert "Verdict : ⚠️ cassant" in capsys.readouterr().out


def test_action_language_input(tmp_path, monkeypatch):
    posts = []

    class FakeGitHub:
        def pr_files(self, number):
            return ["requirements.txt"]

        def file_at(self, path, ref):
            return "pydantic==1.10.13\n" if ref == "BASE" else "pydantic==2.5.0\n"

        def upsert_comment(self, number, body):
            posts.append(body)

    for language, expected in (("fr", "Verdict : ⚠️ cassant"), ("", "Verdict: ⚠️ breaking")):
        env = env_for(tmp_path, INPUT_LANGUAGE=language)
        assert run_action(env, github=FakeGitHub(), checker=lambda u, root, **kw: breaking_report(u)) == 0
        assert expected in posts[-1]


def test_language_reaches_the_analysis(tmp_path, monkeypatch):
    seen = []

    def fake_check(update, root, **kw):
        seen.append(kw.get("language"))
        return breaking_report(update)

    monkeypatch.setattr(cli, "run_check", fake_check)
    main([*ARGS, str(tmp_path), "--language", "fr"])

    class FakeGitHub:
        def pr_files(self, number):
            return ["requirements.txt"]

        def file_at(self, path, ref):
            return "pydantic==1.10.13\n" if ref == "BASE" else "pydantic==2.5.0\n"

        def upsert_comment(self, number, body):
            pass

    run_action(env_for(tmp_path, INPUT_LANGUAGE="fr"), github=FakeGitHub(), checker=fake_check)
    assert seen == ["fr", "fr"]
