"""Minimal GitHub REST client (pull request files, contents, bot comment)."""

from __future__ import annotations

import base64
from collections.abc import Iterator

import httpx

from bumpwise.report import MARKER


class GitHub:
    def __init__(
        self,
        token: str,
        repo: str,
        *,
        api_url: str = "https://api.github.com",
        bot_login: str = "github-actions[bot]",
        client: httpx.Client | None = None,
    ) -> None:
        self._repo = repo
        self._api_url = api_url.rstrip("/")
        self._bot_login = bot_login
        self._client = client or httpx.Client(timeout=30)
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _url(self, path: str) -> str:
        return f"{self._api_url}/repos/{self._repo}/{path}"

    def _pages(self, path: str) -> Iterator[list[dict]]:
        url: str | None = self._url(path)
        params: dict[str, int] | None = {"per_page": 100}
        while url:
            response = self._client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            yield response.json()
            url = response.links.get("next", {}).get("url")
            params = None  # the next link already carries the query string

    def pr_files(self, number: int) -> list[str]:
        return [item["filename"] for page in self._pages(f"pulls/{number}/files") for item in page]

    def file_at(self, path: str, ref: str) -> str | None:
        response = self._client.get(
            self._url(f"contents/{path}"), headers=self._headers, params={"ref": ref}
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        data = response.json()
        content = data.get("content") if isinstance(data, dict) else None
        if not content or data.get("encoding") != "base64":
            return None
        return base64.b64decode(content).decode("utf-8", errors="replace")

    def find_comment(self, number: int, marker: str) -> int | None:
        for page in self._pages(f"issues/{number}/comments"):
            for comment in page:
                author = (comment.get("user") or {}).get("login")
                if author == self._bot_login and marker in (comment.get("body") or ""):
                    return comment["id"]
        return None

    def upsert_comment(self, number: int, body: str) -> None:
        existing = self.find_comment(number, MARKER)
        if existing is None:
            response = self._client.post(
                self._url(f"issues/{number}/comments"), headers=self._headers, json={"body": body}
            )
        else:
            response = self._client.patch(
                self._url(f"issues/comments/{existing}"), headers=self._headers, json={"body": body}
            )
        response.raise_for_status()

