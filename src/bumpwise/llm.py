"""LLM provider interface and Anthropic implementation."""

from __future__ import annotations

from typing import Protocol, TypeVar

import anthropic
import pydantic

T = TypeVar("T", bound=pydantic.BaseModel)

DEFAULT_MODEL = "claude-opus-5-5"
_MAX_TOKENS = 16000
_BETAS = ["server-side-fallback-2026-07-01"]
# shortcut: list prices in USD per million tokens (input, output), copied by hand;
# update when Anthropic changes them. Unknown models get no estimate.
_PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}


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
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0
        self._client = client if client is not None else anthropic.Anthropic(api_key=api_key)

    def parse(self, *, system: str, user: str, schema: type[T]) -> T:
        try:
            message = self._client.beta.messages.parse(
                model=self.model,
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
        usage = getattr(message, "usage", None)
        if usage is not None:  # counted before the checks below: a refused call is billed too
            self.input_tokens += usage.input_tokens or 0
            self.output_tokens += usage.output_tokens or 0
        if message.stop_reason != "end_turn":
            raise LLMError(f"unusable LLM response: stop_reason={message.stop_reason}")
        if message.parsed_output is None:
            raise LLMError("LLM response had no parsed output")
        return message.parsed_output

    def usage_line(self) -> str:
        """Tokens used so far, with a cost estimate for known models; for the logs."""
        line = f"bumpwise: AI usage {self.input_tokens} input + {self.output_tokens} output tokens"
        price = _PRICES.get(self.model)
        if price is None:
            return line
        cost = (self.input_tokens * price[0] + self.output_tokens * price[1]) / 1_000_000
        return f"{line} (about ${cost:.4f} with {self.model})"
