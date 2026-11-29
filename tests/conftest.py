from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class FakeLLM:
    """Test double for the LLM protocol: replays responses in order."""

    def __init__(self, responses: list[BaseModel | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def parse(self, *, system: str, user: str, schema: type[BaseModel]) -> Any:
        self.calls.append({"system": system, "user": user, "schema": schema})
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
