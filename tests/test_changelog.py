import io
import tarfile

import httpx
import pytest
from packaging.version import Version

from bumpwise import changelog as changelog_module
from bumpwise.changelog import (
    MAX_CHANGELOG_CHARS,
    Changelog,
    ChangelogError,
    ChangelogSection,
    fetch_changelog,
    github_repo_from_urls,
    select_sections,
    split_sections,
    version_from_tag,
)


def test_github_repo_from_urls():
    assert github_repo_from_urls(
        {"Source": "https://github.com/pydantic/pydantic/tree/main"}, None
    ) == ("pydantic", "pydantic")
    assert github_repo_from_urls({"Docs": "https://docs.x.io"}, "https://github.com/a/b.git") == (
        "a",
        "b",
    )
    assert github_repo_from_urls({}, None) is None


def test_version_from_tag():
    assert version_from_tag("v2.5.0") == Version("2.5.0")
    assert version_from_tag("sqlalchemy-2.0.23") == Version("2.0.23")
    assert version_from_tag("rel_2_0_23") == Version("2.0.23")
    assert version_from_tag("nightly") is None


MD = (
    "# Changelog\n\n## v2.5.0 (2023-11-13)\n- a\n\n## 2.0 \n"
    "- `orm_mode` renamed to `from_attributes`\n\n## 1.10.13\n- old\n"
)
RST = "2.0.1\n=====\n\n- fix\n\n2.0.0\n-----\n\n- big\n\n1.4.50\n======\n- old\n"


def test_split_and_select_markdown_and_rst():
    assert [s.version for s in select_sections(split_sections(MD), "1.10.13", "2.5.0")] == [
        "2.5.0",
        "2.0",
    ]
    assert [s.version for s in select_sections(split_sections(RST), "1.4.50", "2.0.1")] == [
        "2.0.1",
        "2.0.0",
    ]


def test_split_sections_text_excludes_headings():
    sections = split_sections(RST)
    assert sections[1] == ChangelogSection("2.0.0", "- big")


def test_changelog_text_joins_sections_with_headings():
    log = Changelog(
        [ChangelogSection("2.0", "- x"), ChangelogSection("1.9", "- y")], "https://example.org"
    )
    assert log.text == "## 2.0\n- x\n\n## 1.9\n- y"


PYPI_JSON = {
    "info": {
        "project_urls": {"Source": "https://github.com/pydantic/pydantic"},
        "home_page": None,
    },
    "urls": [],
}


def make_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_prefers_github_releases():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if request.url.path == "/repos/pydantic/pydantic/releases":
            assert request.headers["Authorization"] == "Bearer tok"
            return httpx.Response(
                200,
                json=[
                    {"tag_name": "v2.6.0b1", "body": "beta"},
                    {"tag_name": "v2.5.0", "body": "five"},
                    {"tag_name": "v2.0", "body": None},
                    {"tag_name": "v1.10.13", "body": "old"},
                ],
            )
        return httpx.Response(404)

    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.10.13", "2.5.0", http=http, github_token="tok")
    assert [s.version for s in result.sections] == ["2.5.0", "2.0"]
    assert [s.text for s in result.sections] == ["five", ""]
    assert "v2.6.0b1" not in result.text and "beta" not in result.text
    assert result.source_url.startswith("https://api.github.com/repos/pydantic/pydantic/releases")
    assert [r.url.path for r in seen] == [
        "/pypi/pydantic/json",
        "/repos/pydantic/pydantic/releases",
        "/pypi/pydantic/2.5.0/json",  # sdist changelog is also looked up, then merged
        "/repos/pydantic/pydantic/git/trees/HEAD",  # major bump: migration guides looked up
    ]


def make_sdist(members: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, content in members.items():
            data = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_fetch_falls_back_to_sdist_changelog(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sdist = make_sdist({"pkg-2.0.0/HISTORY.rst": RST, "pkg-2.0.0/docs/readme.txt": "nope"})
    sdist_url = "https://files.pythonhosted.org/packages/pkg-2.0.0.tar.gz"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/pypi/pkg/json":
            return httpx.Response(200, json=PYPI_JSON)
        if path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(200, json=[])
        if path == "/pypi/pkg/2.0.0/json":
            return httpx.Response(
                200,
                json={
                    "urls": [
                        {"packagetype": "bdist_wheel", "url": "https://x/pkg.whl"},
                        {"packagetype": "sdist", "url": sdist_url},
                    ]
                },
            )
        if str(request.url) == sdist_url:
            return httpx.Response(200, content=sdist)
        return httpx.Response(404)

    with make_client(handler) as http:
        result = fetch_changelog("pkg", "1.4.50", "2.0.0", http=http)
    assert [s.version for s in result.sections] == ["2.0.0"]
    assert result.sections[0].text == "- big"
    assert result.source_url == sdist_url
    assert list(tmp_path.iterdir()) == []  # nothing extracted on disk


def test_fetch_raises_when_nothing_found():
    def empty(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if request.url.path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(200, json=[])
        if request.url.path == "/pypi/pydantic/2.0.0/json":
            return httpx.Response(200, json={"urls": []})
        return httpx.Response(404)

    with make_client(empty) as http, pytest.raises(ChangelogError):
        fetch_changelog("pydantic", "1.0", "2.0.0", http=http)

    def rate_limited(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        return httpx.Response(403)

    with make_client(rate_limited) as http, pytest.raises(ChangelogError, match="403"):
        fetch_changelog("pydantic", "1.0", "2.0.0", http=http)


def test_network_error_raises_changelog_error():
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with make_client(boom) as http, pytest.raises(ChangelogError):
        fetch_changelog("pydantic", "1.0", "2.0.0", http=http)


def test_too_long_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        return httpx.Response(
            200, json=[{"tag_name": "v2.0.0", "body": "x" * (MAX_CHANGELOG_CHARS + 1)}]
        )

    with make_client(handler) as http, pytest.raises(ChangelogError, match="max"):
        fetch_changelog("pydantic", "1.0", "2.0.0", http=http)


def test_sdist_over_size_limit_is_refused(monkeypatch):
    monkeypatch.setattr(changelog_module, "MAX_SDIST_BYTES", 10)
    sdist = make_sdist({"pkg-2.0.0/CHANGES": RST})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pkg/json":
            return httpx.Response(200, json={"info": {}, "urls": []})
        if request.url.path == "/pypi/pkg/2.0.0/json":
            return httpx.Response(
                200, json={"urls": [{"packagetype": "sdist", "url": "https://x/pkg.tar.gz"}]}
            )
        return httpx.Response(200, content=sdist)

    with make_client(handler) as http, pytest.raises(ChangelogError):
        fetch_changelog("pkg", "1.4.50", "2.0.0", http=http)


def test_non_version_subheading_stays_in_section():
    text = "## 2.0.0\n### Drops Python 3.8\n- x\n## 1.0\n"
    sections = select_sections(split_sections(text), "1.0", "2.0.0")
    assert [s.version for s in sections] == ["2.0.0"]
    assert "Drops Python 3.8" in sections[0].text and "- x" in sections[0].text


def test_heading_allows_one_leading_word_and_brackets():
    text = "# Version 2.0.0\n- a\n## [1.5.0] - 2020\n- b\n## pydantic v1.0\n- c\n"
    assert [s.version for s in split_sections(text)] == ["2.0.0", "1.5.0", "1.0"]


def test_get_follows_redirects():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/Pydantic/json":
            return httpx.Response(301, headers={"Location": "https://pypi.org/pypi/pydantic/json"})
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if request.url.path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(200, json=[{"tag_name": "v2.0.0", "body": "ok"}])
        return httpx.Response(404)

    with make_client(handler) as http:
        result = fetch_changelog("Pydantic", "1.0", "2.0.0", http=http)
    assert [s.text for s in result.sections] == ["ok"]


def test_oversized_member_is_skipped(monkeypatch):
    monkeypatch.setattr(changelog_module, "MAX_MEMBER_BYTES", 20)
    sdist = make_sdist({"pkg-2.0.0/CHANGES": RST})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pkg/json":
            return httpx.Response(200, json={"info": {}, "urls": []})
        if request.url.path == "/pypi/pkg/2.0.0/json":
            return httpx.Response(
                200, json={"urls": [{"packagetype": "sdist", "url": "https://x/pkg.tar.gz"}]}
            )
        return httpx.Response(200, content=sdist)

    with make_client(handler) as http, pytest.raises(ChangelogError):
        fetch_changelog("pkg", "1.4.50", "2.0.0", http=http)


def test_scan_stops_before_advancing_past_cap(monkeypatch):
    monkeypatch.setattr(changelog_module, "MAX_SCAN_BYTES", 1000)
    sdist = make_sdist({"pkg-2.0.0/data.bin": "\0" * 5000, "pkg-2.0.0/CHANGES": RST})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pkg/json":
            return httpx.Response(200, json={"info": {}, "urls": []})
        if request.url.path == "/pypi/pkg/2.0.0/json":
            return httpx.Response(
                200, json={"urls": [{"packagetype": "sdist", "url": "https://x/pkg.tar.gz"}]}
            )
        return httpx.Response(200, content=sdist)

    with make_client(handler) as http, pytest.raises(ChangelogError):
        fetch_changelog("pkg", "1.4.50", "2.0.0", http=http)


def test_prereleases_between_old_and_new_are_kept():
    # Breaking changes of a major release are often only described in its alpha/beta notes.
    sections = [
        ChangelogSection("2.6.0b1", "future beta"),
        ChangelogSection("2.0", "final"),
        ChangelogSection("2.0b2", "orm_mode renamed to from_attributes"),
        ChangelogSection("2.0a1", "first alpha"),
        ChangelogSection("1.10.13", "old"),
        ChangelogSection("1.10.13rc1", "old rc"),
    ]
    assert [s.version for s in select_sections(sections, "1.10.13", "2.5.0")] == ["2.0", "2.0b2", "2.0a1"]


def test_github_repo_ignores_sponsors_and_prefers_source_keys():
    urls = {
        "Funding": "https://github.com/sponsors/samuelcolvin",
        "Documentation": "https://docs.pydantic.dev",
        "Source": "https://github.com/pydantic/pydantic",
    }
    assert github_repo_from_urls(urls, None) == ("pydantic", "pydantic")
    assert github_repo_from_urls({"Funding": "https://github.com/sponsors/x"}, None) is None
    assert github_repo_from_urls(
        {"Homepage": "https://github.com/a/b", "Repository": "https://github.com/c/d"}, None
    ) == ("c", "d")


def test_fetch_merges_github_releases_and_sdist_changelog():
    # pydantic's GitHub release notes never mention orm_mode; its HISTORY file does.
    history = "## 2.0b2\n- Rename orm_mode to from_attributes\n\n## 2.0\n- final\n\n## 1.10.13\n- old\n"
    sdist = make_sdist({"pydantic-2.5.0/HISTORY.md": history})
    sdist_url = "https://files.pythonhosted.org/packages/pydantic-2.5.0.tar.gz"

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(
                200,
                json=[
                    {"tag_name": "v2.5.0", "body": "five"},
                    {"tag_name": "v2.0", "body": "final"},
                    {"tag_name": "v2.0b2", "body": "Many PRs merged"},
                ],
            )
        if path == "/pypi/pydantic/2.5.0/json":
            return httpx.Response(200, json={"urls": [{"packagetype": "sdist", "url": sdist_url}]})
        if str(request.url) == sdist_url:
            return httpx.Response(200, content=sdist)
        return httpx.Response(404)

    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.10.13", "2.5.0", http=http)
    assert [s.version for s in result.sections] == ["2.5.0", "2.0", "2.0b2"]
    by_version = {s.version: s.text for s in result.sections}
    assert by_version["2.0"] == "- final"  # a text contained in the other is not duplicated
    assert "Many PRs merged" in by_version["2.0b2"]
    assert "Rename orm_mode to from_attributes" in by_version["2.0b2"]
    assert "api.github.com" in result.source_url and sdist_url in result.source_url


def test_sdist_failure_does_not_hide_github_releases():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if request.url.path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(200, json=[{"tag_name": "v2.0", "body": "final"}])
        return httpx.Response(500)

    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.0", "2.0", http=http)
    assert [(s.version, s.text) for s in result.sections] == [("2.0", "final")]


def test_merge_keeps_an_entry_written_by_both_sources_once():
    from bumpwise.changelog import _merge

    release = (
        "* Expose `regex_engine` flag by @utkini in https://github.com/pydantic/pydantic/pull/7768\n"
        "* Only in the release notes"
    )
    history = (
        "* Expose `regex_engine` flag by @utkini in [#7768](https://github.com/pydantic/pydantic/pull/7768)\n"
        "* Rename orm_mode to from_attributes"
    )
    merged = _merge([
        ([ChangelogSection("2.5.0", release)], "gh"),
        ([ChangelogSection("2.5.0", history)], "sdist"),
    ])
    text = merged.sections[0].text
    assert text.count("regex_engine") == 1
    assert "Only in the release notes" in text and "Rename orm_mode to from_attributes" in text


def test_guide_paths_prefer_the_major_version():
    paths = [
        "doc/build/changelog/migration_14.rst",
        "doc/build/changelog/migration_20.rst",
        "doc/build/changelog/migration_21.rst",
        "doc/source/numpy_2_0_migration_guide.rst",
        "doc/source/whatsnew/v1.5.2.rst",
        "doc/source/whatsnew/v2.0.0.rst",
        "docs/migration.md",
        "tests/migration_20.rst",
        "src/migrate.py",
    ]
    assert changelog_module.guide_paths(paths, 2) == [
        "doc/source/whatsnew/v2.0.0.rst",
        "doc/build/changelog/migration_20.rst",
    ]
    assert changelog_module.guide_paths(["docs/migration.md", "docs/upgrading-3.md"], 2) == [
        "docs/migration.md"
    ]
    assert changelog_module.guide_paths(["README.md", "docs/index.rst"], 2) == []


def _guide_handler(releases, tree, guide="", status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/pypi/pydantic/json":
            return httpx.Response(200, json=PYPI_JSON)
        if path == "/repos/pydantic/pydantic/releases":
            return httpx.Response(200, json=releases)
        if path == "/repos/pydantic/pydantic/git/trees/HEAD":
            return httpx.Response(status, json={"tree": [{"path": p, "type": "blob"} for p in tree]})
        if path == "/pydantic/pydantic/HEAD/docs/migration.md":
            return httpx.Response(200, text=guide)
        return httpx.Response(404)

    return handler


def test_major_bump_appends_the_migration_guide():
    handler = _guide_handler(
        [{"tag_name": "v2.0", "body": "five"}], ["docs/migration.md"], "orm_mode renamed"
    )
    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.10.13", "2.0", http=http)
    assert [(s.version, s.text) for s in result.sections] == [
        ("2.0", "five"),
        ("migration guide", "orm_mode renamed"),
    ]


def test_guide_alone_is_enough_and_its_errors_are_ignored():
    handler = _guide_handler([], ["docs/migration.md"], "orm_mode renamed")
    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.10.13", "2.0", http=http)
    assert [s.version for s in result.sections] == ["migration guide"]

    handler = _guide_handler([{"tag_name": "v2.0", "body": "five"}], [], status=500)
    with make_client(handler) as http:
        result = fetch_changelog("pydantic", "1.10.13", "2.0", http=http)
    assert [s.version for s in result.sections] == ["2.0"]


def test_minor_bump_does_not_look_for_guides():
    seen = []
    inner = _guide_handler([{"tag_name": "v1.10.13", "body": "x"}], ["docs/migration.md"], "g")

    def handler(request):
        seen.append(request.url.path)
        return inner(request)

    with make_client(handler) as http:
        fetch_changelog("pydantic", "1.10.12", "1.10.13", http=http)
    assert "/repos/pydantic/pydantic/git/trees/HEAD" not in seen
