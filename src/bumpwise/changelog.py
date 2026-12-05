"""Fetch changelog text between two versions (GitHub releases, else sdist changelog file)."""

from __future__ import annotations

import io
import posixpath
import re
import tarfile
import zipfile
from dataclasses import dataclass

import httpx
from packaging.version import InvalidVersion, Version

from bumpwise.models import GUIDE_LABEL

MAX_CHANGELOG_CHARS = 400_000
MAX_SDIST_BYTES = 50 * 1024 * 1024
MAX_RELEASE_PAGES = 3

_VERSION_TOKEN = r"\d+(?:\.\d+)+(?:(?:a|b|rc)\d+)?"
_TAG_VERSION_RE = re.compile(_VERSION_TOKEN)
_HEADING_RE = re.compile(
    rf"^[#\s\[]*(?P<word>[A-Za-z][\w.-]*\s+)?v?(?P<token>{_VERSION_TOKEN})"
)
_UNDERLINE_RE = re.compile(r"^[=\-~^*]{2,}\s*$")
_GITHUB_RE = re.compile(r"github\.com/([^/\s#?]+)/([^/\s#?]+)")
# github.com/<owner>/... paths that are not repositories (e.g. a "Funding" link).
_GITHUB_NON_REPO_OWNERS = frozenset({"sponsors", "orgs", "marketplace", "apps", "features", "topics"})
_SOURCE_KEY_RE = re.compile(r"source|repo|code|github", re.IGNORECASE)
_CHANGELOG_NAME_RE = re.compile(r"^(CHANGELOG|CHANGES|HISTORY|NEWS)(\.\w+)?$", re.IGNORECASE)
_MAX_MEMBER_DEPTH = 3
MAX_GUIDES = 2
_GUIDE_NAME_RE = re.compile(r"migrat|upgrad|porting|whats-?new", re.IGNORECASE)
_GUIDE_EXTENSIONS = (".md", ".rst", ".txt")
MAX_MEMBER_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 10 * 1024 * 1024
MAX_MEMBERS = 10_000
MAX_SCAN_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class ChangelogSection:
    version: str
    text: str


@dataclass(frozen=True)
class Changelog:
    sections: list[ChangelogSection]
    source_url: str

    @property
    def text(self) -> str:
        return "\n\n".join(f"## {s.version}\n{s.text}" for s in self.sections)


class ChangelogError(Exception):
    """`key` names the reason for the comment (see bumpwise.i18n); `detail` is technical."""

    def __init__(self, detail: str, key: str = "changelog_fetch_failed") -> None:
        super().__init__(detail)
        self.key = key
        self.detail = detail


def github_repo_from_urls(
    project_urls: dict[str, str] | None, home_page: str | None
) -> tuple[str, str] | None:
    urls = project_urls or {}
    preferred = [u for k, u in urls.items() if _SOURCE_KEY_RE.search(str(k))]
    candidates = preferred + [u for u in urls.values() if u not in preferred]
    if home_page:
        candidates.append(home_page)
    for url in candidates:
        match = _GITHUB_RE.search(url if isinstance(url, str) else "")
        if match and match.group(1).lower() not in _GITHUB_NON_REPO_OWNERS:
            owner, repo = match.groups()
            return owner, repo.removesuffix(".git")
    return None


def version_from_tag(tag: str) -> Version | None:
    matches = _TAG_VERSION_RE.findall(tag.replace("_", "."))
    if not matches:
        return None
    try:
        return Version(matches[-1])
    except InvalidVersion:
        return None


def split_sections(text: str) -> list[ChangelogSection]:
    lines = text.splitlines()
    sections: list[ChangelogSection] = []
    current: str | None = None
    body: list[str] = []

    def flush() -> None:
        if current is not None:
            sections.append(ChangelogSection(current, "\n".join(body).strip()))

    i = 0
    while i < len(lines):
        line = lines[i]
        version, skip = _heading_version(line, lines[i + 1] if i + 1 < len(lines) else None)
        if version is not None:
            flush()
            current, body = version, []
            i += 1 + skip
        else:
            body.append(line)
            i += 1
    flush()
    return sections


def _heading_version(line: str, next_line: str | None) -> tuple[str | None, int]:
    """Return (version, number of extra lines to skip) if `line` is a version heading."""
    match = _HEADING_RE.match(line)
    if not match or match.start("token") >= 40:
        return None, 0
    underlined = next_line is not None and bool(_UNDERLINE_RE.match(next_line))
    is_markdown = line.lstrip().startswith("#")
    if is_markdown or underlined or match.group("word") is None:
        return match.group("token"), 1 if underlined else 0
    return None, 0


def select_sections(
    sections: list[ChangelogSection], old: str, new: str
) -> list[ChangelogSection]:
    old_v, new_v = Version(old), Version(new)
    picked: list[tuple[Version, ChangelogSection]] = []
    for section in sections:
        try:
            v = Version(section.version)
        except InvalidVersion:
            continue
        # Pre-releases strictly between old and new are kept: a major release often
        # describes its breaking changes only in its alpha/beta notes.
        if old_v < v <= new_v:
            picked.append((v, section))
    picked.sort(key=lambda pair: pair[0], reverse=True)
    return [section for _, section in picked]


def _get(http: httpx.Client, url: str, **kwargs) -> httpx.Response:
    kwargs.setdefault("follow_redirects", True)
    try:
        response = http.get(url, **kwargs)
    except httpx.HTTPError as exc:
        raise ChangelogError(f"network error on {url}: {exc}") from exc
    if response.status_code >= 400:
        raise ChangelogError(f"HTTP {response.status_code} on {url}")
    return response


def _get_json(http: httpx.Client, url: str, **kwargs) -> object:
    response = _get(http, url, **kwargs)
    try:
        return response.json()
    except ValueError as exc:
        raise ChangelogError(f"invalid JSON from {url}") from exc


def _releases_sections(
    http: httpx.Client, owner: str, repo: str, github_token: str | None
) -> tuple[list[ChangelogSection], str]:
    base = f"https://api.github.com/repos/{owner}/{repo}/releases"
    headers = {"Accept": "application/vnd.github+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    sections: list[ChangelogSection] = []
    for page in range(1, MAX_RELEASE_PAGES + 1):
        data = _get_json(http, base, params={"per_page": 100, "page": page}, headers=headers)
        if not isinstance(data, list):
            raise ChangelogError(f"unexpected response from {base}")
        for release in data:
            version = version_from_tag(str(release.get("tag_name") or ""))
            if version is not None:
                sections.append(ChangelogSection(str(version), release.get("body") or ""))
        if len(data) < 100:
            break
    return sections, f"{base}?per_page=100"


def _sdist_sections(http: httpx.Client, package: str, new: str) -> tuple[list[ChangelogSection], str]:
    data = _get_json(http, f"https://pypi.org/pypi/{package}/{new}/json")
    urls = data.get("urls", []) if isinstance(data, dict) else []
    sdist_url = next((u["url"] for u in urls if u.get("packagetype") == "sdist"), None)
    if sdist_url is None:
        return [], ""
    blob = _download_limited(http, sdist_url)
    return _changelog_texts(blob, sdist_url), sdist_url


def _download_limited(http: httpx.Client, url: str) -> bytes:
    chunks: list[bytes] = []
    size = 0
    try:
        with http.stream("GET", url, follow_redirects=True) as response:
            if response.status_code >= 400:
                raise ChangelogError(f"HTTP {response.status_code} on {url}")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_SDIST_BYTES:
                    raise ChangelogError(f"sdist too large (> {MAX_SDIST_BYTES} bytes): {url}")
                chunks.append(chunk)
    except httpx.HTTPError as exc:
        raise ChangelogError(f"network error on {url}: {exc}") from exc
    return b"".join(chunks)


def _changelog_texts(blob: bytes, url: str) -> list[str]:
    """Texts of candidate changelog members, shallowest first, read in memory only.

    Bounded: members inspected, bytes per member, total bytes and decompressed scan position.
    """
    texts: list[tuple[int, str]] = []
    total = 0

    def keep(depth: int, stream) -> bool:
        nonlocal total
        data = stream.read(MAX_MEMBER_BYTES + 1)
        if len(data) > MAX_MEMBER_BYTES:
            return True  # oversized member: skipped
        total += len(data)
        texts.append((depth, _decode(data)))
        return total < MAX_TOTAL_BYTES

    try:
        if zipfile.is_zipfile(io.BytesIO(blob)):
            with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                for info in archive.infolist()[:MAX_MEMBERS]:
                    depth = _member_depth(info.filename, info.is_dir())
                    if depth:
                        with archive.open(info) as stream:
                            if not keep(depth, stream):
                                break
        else:
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r|*") as tar:
                for count, member in enumerate(tar):
                    if count >= MAX_MEMBERS or member.offset_data + member.size > MAX_SCAN_BYTES:
                        break
                    depth = _member_depth(member.name, not member.isfile())
                    stream = tar.extractfile(member) if depth else None
                    if stream is not None and not keep(depth, stream):
                        break
    except (tarfile.TarError, zipfile.BadZipFile, OSError, EOFError) as exc:
        raise ChangelogError(f"unreadable sdist archive: {url} ({exc})") from exc
    texts.sort(key=lambda pair: pair[0])
    return [text for _, text in texts]


def _member_depth(name: str, is_dir: bool) -> int:
    if is_dir:
        return 0
    parts = [p for p in name.split("/") if p]
    if not parts or len(parts) > _MAX_MEMBER_DEPTH:
        return 0
    if not _CHANGELOG_NAME_RE.match(posixpath.basename(name)):
        return 0
    return len(parts)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


_ENTRY_TAIL_RE = re.compile(r"\s+(?:by\s+@|in\s+\[?#?\d|\(\[?#\d|\(https?://).*$", re.IGNORECASE)
_MIN_ENTRY_KEY_CHARS = 15


def _entry_key(line: str) -> str:
    """The same changelog entry written by two sources, ignoring bullets, author and link."""
    text = line.strip().lstrip("-*+ ").replace("`", "")
    text = _ENTRY_TAIL_RE.sub("", text)
    return " ".join(text.split()).casefold()


def _drop_known_entries(text: str, known: list[str]) -> str:
    keys = {
        k for t in known for line in t.splitlines() if len(k := _entry_key(line)) >= _MIN_ENTRY_KEY_CHARS
    }
    kept = [line for line in text.splitlines() if _entry_key(line) not in keys]
    return "\n".join(kept).strip()


def _merge(parts: list[tuple[list[ChangelogSection], str]]) -> Changelog:
    """Merge sections of several sources by version; distinct texts are concatenated.

    Entries present in both sources (often formatted differently) are kept once.
    """
    texts: dict[Version, list[str]] = {}
    labels: dict[Version, str] = {}
    for sections, _ in parts:
        for section in sections:
            v = Version(section.version)
            labels.setdefault(v, section.version)
            known = texts.setdefault(v, [])
            norm = " ".join(section.text.split())
            if not any(norm in " ".join(t.split()) for t in known):
                known[:] = [t for t in known if " ".join(t.split()) not in norm]
                rest = _drop_known_entries(section.text, known) if known else section.text
                if rest:
                    known.append(rest)
    merged = [
        ChangelogSection(labels[v], "\n\n".join(t for t in texts[v] if t))
        for v in sorted(texts, reverse=True)
    ]
    return Changelog(merged, " + ".join(source for _, source in parts))


def _mentions_major(name: str, major: int) -> bool:
    """`migration_20.rst`, `numpy_2_0_migration_guide.rst`, `v2.0.0.rst` for 2; not `v1.5.2`."""
    return re.search(rf"(?<![\d.]){major}(?:[._-]?0)*(?!\d)", name) is not None


def guide_paths(paths: list[str], major: int) -> list[str]:
    """Migration guides for `major` in a repository tree, most specific first.

    Guides naming the major version win; a generic `migration.md` is only a fallback.
    """
    numbered, generic = [], []
    for path in paths:
        parts = path.lower().split("/")
        name = parts[-1]
        if not name.endswith(_GUIDE_EXTENSIONS) or any("test" in p for p in parts):
            continue
        if not _GUIDE_NAME_RE.search("/".join(parts[-2:])):
            continue
        if _mentions_major(name, major):
            numbered.append(path)
        elif not re.search(r"\d", name) and _GUIDE_NAME_RE.search(name):
            generic.append(path)
    numbered.sort(key=lambda p: (len(p), p))
    return numbered[:MAX_GUIDES] if numbered else sorted(generic, key=len)[:1]


def _guide_sections(
    http: httpx.Client, owner: str, repo: str, major: int, github_token: str | None
) -> list[ChangelogSection]:
    """Migration guides of the default branch; best effort, any error means none."""
    # shortcut: guides are read from the default branch, not the release tag; a guide
    # rewritten for a later major after this one is missed. Upgrade: read the tag's tree.
    headers = {"Accept": "application/vnd.github+json"}
    if github_token:
        headers["Authorization"] = f"Bearer {github_token}"
    try:
        tree = _get_json(
            http,
            f"https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD",
            params={"recursive": "1"},
            headers=headers,
        )
        entries = tree.get("tree", []) if isinstance(tree, dict) else []
        paths = [str(e.get("path")) for e in entries if isinstance(e, dict) and e.get("type") == "blob"]
        sections = []
        for path in guide_paths(paths, major):
            url = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD/{path}"
            data = _download_limited(http, url)
            if len(data) <= MAX_MEMBER_BYTES:
                sections.append(ChangelogSection(GUIDE_LABEL, _decode(data)))
        return sections
    except ChangelogError:
        return []


def _is_major_bump(old: str, new: str) -> bool:
    try:
        return Version(new).major > Version(old).major
    except InvalidVersion:
        return False


def fetch_changelog(
    package: str,
    old: str,
    new: str,
    *,
    http: httpx.Client,
    github_token: str | None = None,
) -> Changelog:
    meta = _get_json(http, f"https://pypi.org/pypi/{package}/json")
    info = meta.get("info", {}) if isinstance(meta, dict) else {}
    repo = github_repo_from_urls(info.get("project_urls"), info.get("home_page"))

    # Both sources are read and merged: GitHub release notes and the sdist's
    # changelog file often describe the same version differently (pydantic's
    # releases never mention orm_mode; its HISTORY file does).
    parts: list[tuple[list[ChangelogSection], str]] = []
    first_error: ChangelogError | None = None

    if repo is not None:
        try:
            sections, source = _releases_sections(http, *repo, github_token)
            selected = select_sections(sections, old, new)
            if selected:
                parts.append((selected, source))
        except ChangelogError as exc:
            first_error = exc

    try:
        texts, source = _sdist_sections(http, package, new)
        for text in texts:
            selected = select_sections(split_sections(text), old, new)
            if selected:
                parts.append((selected, source))
                break
    except ChangelogError as exc:
        first_error = first_error or exc

    found = _merge(parts) if parts else Changelog([], "")
    total = sum(len(s.text) for s in found.sections)
    if total > MAX_CHANGELOG_CHARS:
        raise ChangelogError(
            f"{total}, max {MAX_CHANGELOG_CHARS}", key="changelog_too_long"
        )

    # A major release often documents its breaking changes only in a migration guide.
    if repo is not None and _is_major_bump(old, new):
        for guide in _guide_sections(http, *repo, Version(new).major, github_token):
            if total + len(guide.text) <= MAX_CHANGELOG_CHARS:  # a guide never costs the changelog
                found = Changelog(found.sections + [guide], found.source_url)
                total += len(guide.text)

    if not found.sections:
        reason = f" ({first_error})" if first_error else ""
        raise ChangelogError(f"{package} {old} → {new}{reason}", key="changelog_not_found")
    return found
