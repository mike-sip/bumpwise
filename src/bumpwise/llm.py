"""LLM provider interface and Anthropic implementation."""

from __future__ import annotations

from typing import Protocol, TypeVar

import anthropic
import pydantic

T = TypeVar("T", bound=pydantic.BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"
_MAX_TOKENS = 16000
_BETAS = ["server-side-fallback-2026-07-01"]


class LLMError(Exception):
    """Raised for any unusable LLM response."""


class LLM(Protocol):
    def parse(self, *, system: str, user: str, schema: type[T]) -> T:
        """Return a validated `schema` instance; raise LLMError otherwise."""
        ...


class AnthropicLLM:
    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self._model = model
        self._client = client if client is not None else anthropic.Anthropic(api_key=api_key)

    def parse(self, *, system: str, user: str, schema: type[T]) -> T:
        try:
            message = self._client.beta.messages.parse(
                model=self._model,
                max_tokens=_MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                betas=_BETAS,
                fallbacks="default",
            )
        except (anthropic.APIError, pydantic.ValidationError, ValueError) as exc:
            # ValueError covers malformed JSON in the structured output.
            # Only the exception type is kept: never echo prompt contents.
            raise LLMError(f"LLM request failed: {type(exc).__name__}") from exc
        if message.stop_reason != "end_turn":
            raise LLMError(f"unusable LLM response: stop_reason={message.stop_reason}")
        if message.parsed_output is None:
            raise LLMError("LLM response had no parsed output")
        return message.parsed_output
