"""Offline tests for backtester.translate, against a fake DeepSeek chat completions endpoint."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from backtester.schema import parse_strategy
from backtester.translate import (
    API_KEY_ENV,
    DEEPSEEK_MODEL,
    DEEPSEEK_URL,
    MAX_OUTPUT_TOKENS,
    MAX_TEXT_CHARS,
    TranslationError,
    fill_missing,
    missing_fields,
    system_prompt,
    translate,
)

TEXT = "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30, sprzedawaj, gdy jest poniżej."

SMA_ENTRY = [{"left": {"ind": "sma", "period": 15}, "op": "above",
              "right": {"ind": "sma", "period": 30}}]
SMA_EXIT = [{"left": {"ind": "sma", "period": 15}, "op": "below",
             "right": {"ind": "sma", "period": 30}}]

# Everything except schema_version, as in examples/sol_sma15_sma30.json.
FULL_STRATEGY = {
    "asset": "SOLUSDT",
    "timeframe": "1d",
    "start": "2023-10-24",
    "end": "2026-10-23",
    "direction": "long",
    "entry": SMA_ENTRY,
    "exit": SMA_EXIT,
    "sizing": {"type": "equity_pct", "value": 100},
    "stop_loss_pct": None,
    "take_profit_pct": None,
    "costs": {"fee_pct": 0.05, "slippage_pct": 0.02},
    "initial_capital": 100000,
}


def answer(strategy: dict[str, Any], assumptions=(), unsupported=()) -> str:
    return json.dumps(
        {"strategy": strategy, "assumptions": list(assumptions), "unsupported": list(unsupported)}
    )


class FakeDeepSeek:
    """Answers POST /chat/completions with a fixed message content (or a fixed response)."""

    def __init__(self, content: str | None = None, *, finish_reason: str = "stop",
                 response: httpx.Response | None = None):
        self.content = content
        self.finish_reason = finish_reason
        self.response = response
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.response is not None:
            return self.response
        return httpx.Response(200, json={
            "id": "test",
            "object": "chat.completion",
            "model": DEEPSEEK_MODEL,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": self.content},
                "finish_reason": self.finish_reason,
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def run(fake: FakeDeepSeek, text: str = TEXT):
    return translate(text, api_key="test-key", client=fake.client())


def test_full_answer_has_nothing_missing_and_validates():
    result = run(FakeDeepSeek(answer(FULL_STRATEGY)))
    assert result.missing == ()
    assert result.draft["schema_version"] == 1
    strategy = parse_strategy(result.draft)
    assert strategy.asset == "SOLUSDT"
    assert strategy.entry[0].op == "above"


def test_partial_answer_lists_missing_fields_in_schema_order():
    partial = {"asset": "SOLUSDT", "entry": SMA_ENTRY, "exit": SMA_EXIT,
               "costs": {"fee_pct": 0.1}}
    result = run(FakeDeepSeek(answer(partial, assumptions=["SOL jako SOLUSDT."])))
    assert result.missing == (
        "timeframe", "start", "end", "direction", "sizing", "stop_loss_pct",
        "take_profit_pct", "costs.slippage_pct", "initial_capital",
    )
    assert result.assumptions == ("SOL jako SOLUSDT.",)
    assert result.unsupported == ()


def test_unsupported_parts_are_returned():
    result = run(FakeDeepSeek(answer({"entry": [], "exit": []}, unsupported=["MACD"])))
    assert result.unsupported == ("MACD",)


def test_schema_version_comes_from_code_not_from_the_model():
    result = run(FakeDeepSeek(answer({**FULL_STRATEGY, "schema_version": 7})))
    assert result.draft["schema_version"] == 1


def test_missing_fields_of_empty_draft_lists_every_field():
    assert missing_fields({})[0] == "asset"
    assert "schema_version" not in missing_fields({})
    assert missing_fields({"sizing": {}}).count("sizing.type") == 1


def test_request_payload():
    fake = FakeDeepSeek(answer(FULL_STRATEGY))
    run(fake)
    (request,) = fake.requests
    assert str(request.url) == DEEPSEEK_URL
    assert request.method == "POST"
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body["model"] == DEEPSEEK_MODEL
    assert body["response_format"] == {"type": "json_object"}
    assert body["thinking"] == {"type": "disabled"}
    assert body["temperature"] == 0
    assert body["max_tokens"] == MAX_OUTPUT_TOKENS
    assert body["stream"] is False
    system, user = body["messages"]
    assert system == {"role": "system", "content": system_prompt()}
    assert user == {"role": "user", "content": TEXT}


def test_system_prompt_names_allowed_values_and_omits_schema_version():
    prompt = system_prompt()
    assert "JSON" in prompt
    for name in ("close, sma, ema, rsi", "crosses_above", "equity_pct, risk_pct"):
        assert name in prompt
    schema = json.loads(prompt.split("JSON schema of \"strategy\":\n", 1)[1])
    assert "schema_version" not in schema["properties"]
    assert "schema_version" not in schema["required"]
    assert "asset" in schema["required"]


def test_api_key_from_environment(monkeypatch):
    monkeypatch.setenv(API_KEY_ENV, "env-key")
    fake = FakeDeepSeek(answer(FULL_STRATEGY))
    translate(TEXT, client=fake.client())
    assert fake.requests[0].headers["authorization"] == "Bearer env-key"


def test_missing_api_key(monkeypatch):
    monkeypatch.delenv(API_KEY_ENV, raising=False)
    with pytest.raises(TranslationError, match=API_KEY_ENV):
        translate(TEXT, client=FakeDeepSeek(answer(FULL_STRATEGY)).client())


@pytest.mark.parametrize("text", ["", "   \n"])
def test_empty_text(text):
    with pytest.raises(TranslationError, match="empty"):
        run(FakeDeepSeek(answer(FULL_STRATEGY)), text)


def test_text_too_long_is_rejected_before_any_request():
    fake = FakeDeepSeek(answer(FULL_STRATEGY))
    with pytest.raises(TranslationError, match=str(MAX_TEXT_CHARS)):
        run(fake, "x" * (MAX_TEXT_CHARS + 1))
    assert fake.requests == []


def test_api_error_shows_its_message():
    response = httpx.Response(401, json={"error": {"message": "Authentication Fails"}})
    with pytest.raises(TranslationError, match="HTTP 401: Authentication Fails"):
        run(FakeDeepSeek(response=response))


def test_transport_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(TranslationError, match="request failed"):
        translate(TEXT, api_key="test-key", client=client)


def test_unexpected_response_format():
    with pytest.raises(TranslationError, match="unexpected response format"):
        run(FakeDeepSeek(response=httpx.Response(200, json={"choices": []})))


def test_cut_off_answer():
    with pytest.raises(TranslationError, match="cut off"):
        run(FakeDeepSeek('{"strategy": {', finish_reason="length"))


def test_other_finish_reason():
    with pytest.raises(TranslationError, match="content_filter"):
        run(FakeDeepSeek(answer(FULL_STRATEGY), finish_reason="content_filter"))


@pytest.mark.parametrize("content", ["", "  ", None])
def test_empty_answer(content):
    with pytest.raises(TranslationError, match="empty answer"):
        run(FakeDeepSeek(content))


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "not valid JSON"),
        ("[]", "no 'strategy' object"),
        ('{"strategy": "SOL"}', "no 'strategy' object"),
        ('{"strategy": {}, "unsupported": []}', "'assumptions' list"),
        ('{"strategy": {}, "assumptions": [], "unsupported": [1]}', "'unsupported' list"),
    ],
)
def test_unusable_answer(content, message):
    with pytest.raises(TranslationError, match=message):
        run(FakeDeepSeek(content))


BASE = {key: value for key, value in FULL_STRATEGY.items() if key not in ("entry", "exit")}


def test_fill_missing_fills_only_gaps_and_text_wins():
    draft = {"schema_version": 1, "asset": "BTCUSDT", "entry": SMA_ENTRY, "exit": SMA_EXIT,
             "costs": {"fee_pct": 0.1}}
    merged, filled = fill_missing(draft, BASE)
    assert merged["asset"] == "BTCUSDT"
    assert merged["costs"] == {"fee_pct": 0.1, "slippage_pct": 0.02}
    assert filled == (
        "timeframe", "start", "end", "direction", "sizing", "stop_loss_pct",
        "take_profit_pct", "costs.slippage_pct", "initial_capital",
    )
    assert missing_fields(merged) == ()
    assert parse_strategy(merged).costs.fee_pct == 0.1
    assert draft["costs"] == {"fee_pct": 0.1}  # the input is not modified


def test_fill_missing_leaves_what_the_base_lacks():
    merged, filled = fill_missing({"schema_version": 1, "entry": [], "exit": []},
                                  {"initial_capital": 5000})
    assert filled == ("initial_capital",)
    assert "asset" in missing_fields(merged)


def test_fill_missing_with_empty_base_changes_nothing():
    draft = {"schema_version": 1, "entry": SMA_ENTRY}
    assert fill_missing(draft, {}) == (draft, ())


@pytest.mark.parametrize("key", ["entry", "exit", "schema_version", "fees"])
def test_base_cannot_hold_rules_or_unknown_fields(key):
    with pytest.raises(TranslationError, match=f"cannot contain '{key}'; allowed: asset, "):
        fill_missing({}, {key: []})


def test_base_must_be_an_object():
    with pytest.raises(TranslationError, match="JSON object"):
        fill_missing({}, [])
