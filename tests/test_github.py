import json

import httpx

from bumpwise.github import GitHub
from bumpwise.report import MARKER


def make_gh(handler):
    requests = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(wrapped))
    return GitHub("tok", "o/r", client=client), requests


def comments_handler(existing):
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=existing)
        return httpx.Response(200, json={})

    return handler


HUMAN_AND_BOT = [
    {"id": 1, "user": {"login": "alice"}, "body": MARKER},
    {"id": 2, "user": {"login": "github-actions[bot]"}, "body": MARKER + "x"},
]


def test_find_comment_ignores_humans_quoting_marker():
    gh, requests = make_gh(comments_handler(HUMAN_AND_BOT))
    assert gh.find_comment(7, MARKER) == 2
    assert requests[0].url.path == "/repos/o/r/issues/7/comments"
    assert requests[0].headers["Authorization"] == "Bearer tok"
    assert requests[0].headers["Accept"] == "application/vnd.github+json"
    assert requests[0].headers["X-GitHub-Api-Version"] == "2022-11-28"


def test_find_comment_none_when_absent():
    gh, _ = make_gh(comments_handler([HUMAN_AND_BOT[0]]))
    assert gh.find_comment(7, MARKER) is None


def test_upsert_patches_existing_else_posts():
    gh, requests = make_gh(comments_handler(HUMAN_AND_BOT))
    gh.upsert_comment(7, "hello")
    write = requests[-1]
    assert write.method == "PATCH"
    assert write.url.path == "/repos/o/r/issues/comments/2"
    assert json.loads(write.content) == {"body": "hello"}

    gh, requests = make_gh(comments_handler([HUMAN_AND_BOT[0]]))
    gh.upsert_comment(7, "hello")
    write = requests[-1]
    assert write.method == "POST"
    assert write.url.path == "/repos/o/r/issues/7/comments"
    assert json.loads(write.content) == {"body": "hello"}


def test_pr_files_paginates_and_file_at_404():
    def handler(request):
        path = request.url.path
        if path == "/repos/o/r/pulls/7/files":
            if request.url.params.get("page") == "2":
                return httpx.Response(200, json=[{"filename": "c.txt"}])
            return httpx.Response(
                200,
                json=[{"filename": "a.txt"}, {"filename": "b.txt"}],
                headers={
                    "Link": '<https://api.github.com/repos/o/r/pulls/7/files?page=2>; rel="next"'
                },
            )
        if path == "/repos/o/r/contents/req.txt":
            assert request.url.params["ref"] == "abc"
            assert request.headers["Accept"] == "application/vnd.github.raw+json"
            return httpx.Response(200, content="pydantic==2.5.0\né".encode())
        return httpx.Response(404, json={"message": "Not Found"})

    gh, _ = make_gh(handler)
    assert gh.pr_files(7) == ["a.txt", "b.txt", "c.txt"]
    assert gh.file_at("req.txt", "abc") == "pydantic==2.5.0\né"
    assert gh.file_at("missing.txt", "abc") is None


def test_file_at_reads_large_file_via_raw_media_type():
    big = "x==1\n" * 400_000  # ~2.4 MB: the JSON contents API would return no content

    def handler(request):
        assert request.headers["Accept"] == "application/vnd.github.raw+json"
        return httpx.Response(200, content=big.encode())

    gh, _ = make_gh(handler)
    assert gh.file_at("req.txt", "abc") == big


def test_file_at_quotes_special_characters_in_path():
    seen = []

    def handler(request):
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, text="x==1\n")

    gh = GitHub("tok", "o/r", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert gh.file_at("reqs/#dev?.txt", "abc") == "x==1\n"
    assert seen[0].startswith("/repos/o/r/contents/reqs/%23dev%3F.txt?")
