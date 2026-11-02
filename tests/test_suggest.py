"""Offline tests for backtester.suggest: the request, and how proposals are checked."""

from __future__ import annotations

import json

import httpx
import pytest
from test_translate import FakeDeepSeek

from backtester import search
from backtester.suggest import (
    MAX_OUTPUT_TOKENS,
    SuggestionError,
    parse_answer,
    suggest,
    system_prompt,
    user_message,
)
from backtester.translate import DEEPSEEK_MODEL, DEEPSEEK_URL

SMA = {"ind": "sma", "period": 15}
SLOW = {"ind": "sma", "period": 30}
STRATEGY = {
    "schema_version": 1,
    "asset": "SOLUSDT",
    "timeframe": "1d",
    "start": "2023-10-24",
    "end": "2026-10-23",
    "direction": "long",
    "entry": [{"left": SMA, "op": "above", "right": SLOW}],
    "exit": [{"left": SMA, "op": "below", "right": SLOW}],
    "sizing": {"type": "equity_pct", "value": 100},
    "stop_loss_pct": 5,
    "take_profit_pct": None,
    "costs": {"fee_pct": 0.05, "slippage_pct": 0.02},
    "initial_capital": 100000,
}

NARROW = {
    "name": "Wąsko wokół obecnych",
    "reason": "Sprawdza, czy wynik trzyma się przy małych zmianach.",
    "metric": "total_return_pct",
    "split": {"mode": "train_test", "train_end": "2025-10-23"},
    "ranges": {
        "sma(15)": {"from": 10, "to": 20, "step": 1, "reason": "szybka średnia ±5"},
        "sma(30)": {"from": 25, "to": 35, "step": 1, "reason": "wolna średnia ±5"},
    },
}
WALK = {
    "name": "Walk-forward ze stopem",
    "reason": "Stop i średnie wybierane co kwartał.",
    "metric": "return_over_drawdown",
    "split": {"mode": "walk_forward", "train_days": 365, "test_days": 90},
    "ranges": {"stop_loss_pct": {"from": 2, "to": 10, "step": 2}},
}


def answer(*suggestions) -> str:
    return json.dumps({"suggestions": list(suggestions)}, ensure_ascii=False)


def run(fake: FakeDeepSeek, language="pl"):
    return suggest(STRATEGY, language=language, api_key="test-key", client=fake.client())


def test_request_has_the_strategy_its_parameters_and_limits_but_no_result():
    fake = FakeDeepSeek(answer(NARROW))
    run(fake, language="en")

    (request,) = fake.requests
    assert str(request.url) == DEEPSEEK_URL
    body = json.loads(request.content)
    assert body["model"] == DEEPSEEK_MODEL
    assert body["response_format"] == {"type": "json_object"}
    assert body["temperature"] == 0
    assert body["max_tokens"] == MAX_OUTPUT_TOKENS
    system, user = body["messages"]
    assert system["content"] == system_prompt("en")
    assert "written in English" in system["content"]
    sent = json.loads(user["content"])
    assert user["content"] == user_message(STRATEGY)
    assert sent["strategy"] == STRATEGY
    assert sent["window"] == {
        "start": "2023-10-24",
        "end": "2026-10-23",
        "days": 1096,
        "timeframe": "1d",
        "candles": 1096,
    }
    assert [(p["id"], p["current"], p["used_in"]) for p in sent["parameters"]] == [
        ("sma(15)", 15, ["entry", "exit"]),
        ("sma(30)", 30, ["entry", "exit"]),
        ("stop_loss_pct", 5, ["stop_loss_pct"]),
    ]
    assert sent["limits"]["suggested_max_combinations"] == 1000
    assert sent["limits"]["max_indicator_period"] == 300
    assert set(sent) == {"strategy", "window", "parameters", "limits"}


def test_prompt_says_a_search_cannot_add_a_stop_or_take_profit():
    # Without this the model proposed varying stop_loss_pct and take_profit_pct for a strategy
    # that has neither (seen on the server on 2026-11-02).
    prompt = system_prompt("pl")
    assert "(only when they are among the parameters)" in prompt
    assert 'has no "stop_loss_pct" or "take_profit_pct" parameter, and a search cannot add one' in (
        prompt
    )


def test_proposals_become_search_specs_with_their_reasons():
    first, second = run(FakeDeepSeek(answer(NARROW, WALK)))

    assert first.name == "Wąsko wokół obecnych"
    assert first.spec == {
        "ranges": {
            "sma(15)": {"from": 10, "to": 20, "step": 1},
            "sma(30)": {"from": 25, "to": 35, "step": 1},
        },
        "metric": "total_return_pct",
        "train_end": "2025-10-23",
    }
    assert first.reasons == {"sma(15)": "szybka średnia ±5", "sma(30)": "wolna średnia ±5"}
    assert first.errors == ()
    assert second.spec["walk_forward"] == {"train_days": 365, "test_days": 90}
    assert "train_end" not in second.spec
    assert second.errors == ()
    # Each proposal is a valid search as it stands.
    for proposal in (first, second):
        search.validate_spec({"strategy": STRATEGY, **proposal.spec})


def test_a_proposal_with_problems_is_kept_with_the_problems_listed():
    bad = {
        **NARROW,
        "split": {"mode": "rolling"},
        "ranges": {
            "ema(9)": {"from": 1, "to": 2, "step": 1},
            "sma(15)": {"from": 1, "to": 300, "step": 1},
            "sma(30)": {"from": 1, "to": 400, "step": 1},
        },
    }
    (proposal,) = run(FakeDeepSeek(answer(bad)))

    assert proposal.errors[0] == (
        "split.mode must be one of none, train_test, walk_forward; got 'rolling'"
    )
    assert any("unknown parameter 'ema(9)'" in error for error in proposal.errors)
    assert any("120000 combinations, more than the maximum" in error for error in proposal.errors)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "not valid JSON"),
        (json.dumps({"suggestions": []}), "no 'suggestions' list"),
        (answer("text"), "not an object"),
        (answer({**NARROW, "name": " "}), "has no name"),
        (answer({**NARROW, "ranges": []}), "has no 'ranges' object"),
    ],
)
def test_unusable_answers(content, message):
    with pytest.raises(SuggestionError, match=message):
        parse_answer(content, STRATEGY)


def test_unsupported_language_and_invalid_strategy_cost_no_request():
    fake = FakeDeepSeek(answer(NARROW))
    with pytest.raises(SuggestionError, match="unsupported language 'de'; allowed: pl, en"):
        run(fake, language="de")
    with pytest.raises(SuggestionError, match="the strategy is invalid"):
        suggest({**STRATEGY, "timeframe": "1w"}, api_key="test-key", client=fake.client())
    assert fake.requests == []


def test_api_errors_become_suggestion_errors():
    fake = FakeDeepSeek(response=httpx.Response(500, json={"error": {"message": "busy"}}))
    with pytest.raises(SuggestionError, match="DeepSeek API error: HTTP 500: busy"):
        run(fake)
