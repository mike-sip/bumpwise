from bumpwise.detect import FileChange, detect_updates, is_dependency_file, parse_versions
from bumpwise.models import PackageUpdate


def test_is_dependency_file():
    assert is_dependency_file("requirements-dev.txt")
    assert is_dependency_file("requirements/prod.txt")
    assert is_dependency_file("sub/pyproject.toml")
    assert is_dependency_file("uv.lock") and is_dependency_file("Pipfile.lock")
    assert not is_dependency_file("README.md") and not is_dependency_file("package-lock.json")


def test_requirements_specifier_forms():
    text = (
        "# commentaire\n-r base.txt\n-e .\n--index-url https://x\n"
        "Pydantic_Core==2.14.1\n"
        "requests[socks]==2.31.0 ; python_version >= '3.8'\n"
        "urllib3>=1.26,<3\n"
        "idna==3.4 \\\n    --hash=sha256:abc \\\n    --hash=sha256:def\n"
        "attrs~=23.1\n"
        "six\n"
        "not a valid line !!\n"
        "git+https://github.com/x/y.git#egg=y\n"
    )
    assert parse_versions("requirements.txt", text) == {
        "pydantic-core": "2.14.1",
        "requests": "2.31.0",
        "urllib3": "1.26",
        "idna": "3.4",
        "attrs": "23.1",
    }


def test_pyproject_pep621_groups_and_poetry():
    text = """
[project]
dependencies = ["pydantic>=1.10.13"]
[project.optional-dependencies]
db = ["SQLAlchemy==1.4.50"]
[dependency-groups]
dev = ["pytest==8.0.0", {include-group = "x"}]
[tool.poetry.dependencies]
python = "^3.9"
httpx = "^0.25.0"
rich = {version = "~13.7", extras = ["jupyter"]}
"""
    assert parse_versions("pyproject.toml", text) == {
        "pydantic": "1.10.13",
        "sqlalchemy": "1.4.50",
        "pytest": "8.0.0",
        "httpx": "0.25.0",
        "rich": "13.7",
    }


def test_lockfiles():
    lock = '[[package]]\nname = "Pydantic"\nversion = "2.5.0"\n'
    assert parse_versions("poetry.lock", lock) == {"pydantic": "2.5.0"}
    assert parse_versions("uv.lock", lock) == {"pydantic": "2.5.0"}
    pip = (
        '{"default": {"requests": {"version": "==2.32.3"}},'
        ' "develop": {"pytest": {"version": "==8.0.0"}}}'
    )
    assert parse_versions("Pipfile.lock", pip) == {"requests": "2.32.3", "pytest": "8.0.0"}


def test_broken_file_yields_empty():
    assert parse_versions("pyproject.toml", "[[[") == {}
    assert parse_versions("Pipfile.lock", "{") == {}


def test_detect_single_and_grouped():
    changes = [
        FileChange(
            "requirements.txt",
            "pydantic==1.10.13\nrequests==2.31.0\nsix==1.16.0\n",
            "pydantic==2.5.0\nrequests==2.32.3\nsix==1.16.0\nnew==1.0\n",
        )
    ]
    assert detect_updates(changes) == [
        PackageUpdate("pydantic", "1.10.13", "2.5.0"),
        PackageUpdate("requests", "2.31.0", "2.32.3"),
    ]


def test_lockfile_wins_over_manifest():
    changes = [
        FileChange(
            "pyproject.toml",
            '[project]\ndependencies=["pydantic>=1.10"]',
            '[project]\ndependencies=["pydantic>=2.5"]',
        ),
        FileChange(
            "uv.lock",
            '[[package]]\nname="pydantic"\nversion="1.10.13"\n',
            '[[package]]\nname="pydantic"\nversion="2.5.2"\n',
        ),
    ]
    assert detect_updates(changes) == [PackageUpdate("pydantic", "1.10.13", "2.5.2")]


def test_non_dependency_and_new_files_ignored():
    assert (
        detect_updates([FileChange("app.py", "a", "b"), FileChange("requirements.txt", None, "x==1\n")])
        == []
    )


def test_inline_comments_stripped():
    assert parse_versions("requirements.txt", "x==1.0  # via y\n# only\n") == {"x": "1.0"}


def test_poetry_range_constraint():
    text = '[tool.poetry.dependencies]\nx = ">=1.0,<2.0"\n'
    assert parse_versions("pyproject.toml", text) == {"x": "1.0"}


def test_downgrade_is_not_an_update():
    changes = [
        FileChange(
            "requirements.txt",
            "pydantic==2.5.0\nrequests==2.31.0\n",
            "pydantic==1.10.13\nrequests==2.32.3\n",
        )
    ]
    assert detect_updates(changes) == [PackageUpdate("requests", "2.31.0", "2.32.3")]


def test_lockfile_in_diff_wins_even_when_its_entry_did_not_change():
    changes = [
        FileChange("pyproject.toml", '[project]\ndependencies=["pydantic>=1.10"]', '[project]\ndependencies=["pydantic>=2.0"]'),
        FileChange("uv.lock", '[[package]]\nname="pydantic"\nversion="2.5.0"\n[[package]]\nname="x"\nversion="1"\n',
                   '[[package]]\nname="pydantic"\nversion="2.5.0"\n[[package]]\nname="x"\nversion="2"\n'),
    ]
    # Only the manifest bound moved; the locked pydantic version is unchanged: no pydantic update.
    assert detect_updates(changes) == [PackageUpdate("x", "1", "2")]


def test_lock_with_several_versions_of_a_package_uses_the_highest():
    lock = '[[package]]\nname="numpy"\nversion="1.26.4"\n[[package]]\nname="numpy"\nversion="1.24.4"\n'
    assert parse_versions("uv.lock", lock) == {"numpy": "1.26.4"}


def test_poetry_alternative_constraints():
    text = '[tool.poetry.dependencies]\nhttpx = "^0.25||^0.26"\n'
    assert parse_versions("pyproject.toml", text) == {"httpx": "0.25"}
