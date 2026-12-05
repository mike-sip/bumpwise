from __future__ import annotations

from types import SimpleNamespace

import anthropic
import httpx
import pydantic
import pytest
from conftest import FakeLLM
from pydantic import BaseModel

from bumpwise.llm import AnthropicLLM, LLMError


class Out(BaseModel):
    ok: bool


class StubClient:
    def __init__(self, result=None, exc=None):
        self.kwargs: dict = {}
        self._result = result
        self._exc = exc
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        self.kwargs = kwargs
        if self._exc is not None:
            raise self._exc
        return self._result


def test_parse_returns_parsed_output():
    client = StubClient(result=SimpleNamespace(stop_reason="end_turn", parsed_output=Out(ok=True)))
    assert AnthropicLLM("k", client=client).parse(system="s", user="u", schema=Out) == Out(ok=True)
    kw = client.kwargs
    assert kw["model"] == "claude-opus-5-5" and kw["output_format"] is Out and kw["system"] == "s"
    assert kw["messages"] == [{"role": "user", "content": "u"}]
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"


def test_custom_model_is_used():
    client = StubClient(result=SimpleNamespace(stop_reason="end_turn", parsed_output=Out(ok=True)))
    AnthropicLLM("k", model="m-x", client=client).parse(system="s", user="u", schema=Out)
    assert client.kwargs["model"] == "m-x"


@pytest.mark.parametrize(
    "result",
    [
        SimpleNamespace(stop_reason="refusal", parsed_output=None),
        SimpleNamespace(stop_reason="max_tokens", parsed_output=None),
        SimpleNamespace(stop_reason="end_turn", parsed_output=None),
    ],
)
def test_unusable_responses_raise(result):
    with pytest.raises(LLMError):
        AnthropicLLM("k", client=StubClient(result=result)).parse(system="s", user="u", schema=Out)


def test_api_and_validation_errors_raise():
    for exc in (
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")),
        pydantic.ValidationError.from_exception_data("Out", []),
    ):
        with pytest.raises(LLMError):
            AnthropicLLM("k", client=StubClient(exc=exc)).parse(system="s", user="u", schema=Out)


def test_fake_llm_replays_in_order_and_records_calls():
    boom = RuntimeError("boom")
    fake = FakeLLM([Out(ok=True), boom, Out(ok=False)])
    assert fake.parse(system="s1", user="u1", schema=Out) == Out(ok=True)
    with pytest.raises(RuntimeError):
        fake.parse(system="s2", user="u2", schema=Out)
    assert fake.parse(system="s3", user="u3", schema=Out) == Out(ok=False)
    assert [c["user"] for c in fake.calls] == ["u1", "u2", "u3"]
    assert fake.calls[0] == {"system": "s1", "user": "u1", "schema": Out}


def test_malformed_json_becomes_llm_error():
    with pytest.raises(LLMError):
        AnthropicLLM("k", client=StubClient(exc=ValueError("Expecting value"))).parse(system="s", user="u", schema=Out)


def test_usage_is_accumulated_and_priced():
    usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000)
    result = SimpleNamespace(stop_reason="end_turn", parsed_output=Out(ok=True), usage=usage)
    llm = AnthropicLLM("k", client=StubClient(result=result))
    llm.parse(system="s", user="u", schema=Out)
    llm.parse(system="s", user="u", schema=Out)
    assert (llm.input_tokens, llm.output_tokens) == (2_000_000, 200_000)
    assert llm.usage_line().endswith("(about $12.0000 with claude-opus-5-5)")


def test_refused_call_is_still_counted_and_unknown_model_has_no_price():
    usage = SimpleNamespace(input_tokens=10, output_tokens=5)
    result = SimpleNamespace(stop_reason="refusal", parsed_output=None, usage=usage)
    llm = AnthropicLLM("k", model="m-x", client=StubClient(result=result))
    with pytest.raises(LLMError):
        llm.parse(system="s", user="u", schema=Out)
    assert llm.usage_line() == "bumpwise: AI usage 10 input + 5 output tokens"
