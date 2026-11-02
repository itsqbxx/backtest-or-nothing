"""Search settings proposed by the language model: several ways to vary a strategy.

The model sees only the strategy and its parameters, never a backtest or a search result,
so it cannot aim the ranges at combinations that did well. It only proposes: every
proposal is checked like a search the user typed (``search.validate_spec``), may fill the
search form, and nothing runs until the user starts the search. The names and reasons are
the model's words, shown as such; what the engine does is still described by code.

The request goes through ``translate.chat_json``, so the network stays in ``translate.py``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx

from backtester import search, translate
from backtester.engine import WARMUP_BARS
from backtester.schema import CANDLES_PER_DAY, StrategyValidationError, parse_strategy

# Languages the model writes the names and reasons in (the page language).
LANGUAGES = {"pl": "Polish", "en": "English"}
# The model is asked for this many different proposals.
MIN_SUGGESTIONS = 2
MAX_SUGGESTIONS = 4
# Proposals are asked to stay within this many combinations (or the search limit, if lower),
# so each runs in well under a minute; a larger one is still allowed up to the search limit.
SUGGESTED_COMBINATIONS = 1000
MAX_OUTPUT_TOKENS = 3000
SPLIT_MODES = ("none", "train_test", "walk_forward")


class SuggestionError(Exception):
    """No proposals: bad input, API error or an unusable model answer."""


@dataclass(frozen=True)
class Suggestion:
    """One proposal. ``spec`` is a search spec without the strategy (ranges, metric and
    either train_end or walk_forward); ``reasons`` holds the model's reason per parameter
    id; ``errors`` lists what ``search.validate_spec`` found wrong (empty: it can run)."""

    name: str
    reason: str
    spec: dict[str, Any]
    reasons: dict[str, str]
    errors: tuple[str, ...]


def suggest(
    strategy_json: dict[str, Any],
    *,
    language: str = "pl",
    api_key: str | None = None,
    client: httpx.Client | None = None,
) -> tuple[Suggestion, ...]:
    """Ask the model for several search proposals for this strategy. Raises SuggestionError."""
    if language not in LANGUAGES:
        raise SuggestionError(f"unsupported language {language!r}; allowed: {', '.join(LANGUAGES)}")
    try:
        parse_strategy(strategy_json)  # refuse an invalid strategy before a paid request
    except StrategyValidationError as exc:
        raise SuggestionError(f"the strategy is invalid: {'; '.join(exc.errors)}") from None
    parameters = search.find_parameters(strategy_json)
    if not parameters:
        raise SuggestionError("the strategy has no parameters to vary")
    try:
        content = translate.chat_json(
            system_prompt(language),
            user_message(strategy_json),
            max_tokens=MAX_OUTPUT_TOKENS,
            api_key=api_key,
            client=client,
        )
    except translate.TranslationError as exc:
        raise SuggestionError(str(exc)) from None
    return parse_answer(content, strategy_json)


def user_message(strategy_json: dict[str, Any]) -> str:
    """What the model is told about the strategy: the strategy, its window, its parameters
    and the limits. Never a result."""
    strategy = parse_strategy(strategy_json)
    days = (strategy.end - strategy.start).days + 1
    parameters = [
        {
            "id": p.id,
            "kind": p.kind,
            "current": p.current,
            "compared_with" if p.kind == "value" else "indicator": p.indicator,
            "used_in": sorted({place.split("[")[0] for place in p.places}),
        }
        for p in search.find_parameters(strategy_json)
    ]
    limit = search.max_combinations(strategy)
    return json.dumps(
        {
            "strategy": strategy_json,
            "window": {
                "start": str(strategy.start),
                "end": str(strategy.end),
                "days": days,
                "timeframe": strategy.timeframe,
                "candles": days * CANDLES_PER_DAY[strategy.timeframe],
            },
            "parameters": parameters,
            "limits": {
                "suggested_max_combinations": min(SUGGESTED_COMBINATIONS, limit),
                "max_combinations_without_walk_forward": limit,
                "max_indicator_period": WARMUP_BARS,
            },
        },
        ensure_ascii=False,
    )


def system_prompt(language: str) -> str:
    return _PROMPT.format(
        min=MIN_SUGGESTIONS,
        max=MAX_SUGGESTIONS,
        language=LANGUAGES[language],
        metrics=", ".join(search.METRICS),
        modes=", ".join(SPLIT_MODES),
    )


_PROMPT = """\
You help a trader plan a parameter search for a backtest. You get a trading strategy (JSON \
for a deterministic backtesting engine on Binance candles), the parameters a search can vary \
and the limits. You never see any backtest result. Propose {min} to {max} clearly different \
ways to search, for example: a narrow search around the current values, a wide exploration, \
one that varies the stop loss and take profit (only when they are among the parameters), \
one that tests robustness with a train / test split or walk-forward. Answer with one JSON \
object and nothing else:
{{"suggestions": [{{"name": "...", "reason": "...", "metric": "...", \
"split": {{"mode": "...", "train_end": "YYYY-MM-DD", "train_days": 365, "test_days": 90}}, \
"ranges": {{"<parameter id>": {{"from": 5, "to": 30, "step": 5, "reason": "..."}}}}}}]}}

Rules:
- "name": a short title (at most 6 words); "reason": one or two sentences on what this \
search can show. Every "name" and "reason" is written in {language}.
- "ranges": use only parameter ids from the input, exactly as written. A parameter left out \
keeps its current value. A strategy without a stop loss or take profit has no \
"stop_loss_pct" or "take_profit_pct" parameter, and a search cannot add one. Each range \
has "from" <= "to" and "step" > 0, includes the current value when sensible, and has a \
short "reason" in {language}.
- Indicator periods ("kind": "period") are whole numbers from 1 to max_indicator_period; \
for a moving average pair keep the fast one shorter than the slow one where the strategy \
compares them. RSI thresholds stay between 0 and 100. "stop_loss_pct" and \
"take_profit_pct" are percent distances from the entry price, above 0; fit them to the \
timeframe (smaller on short intervals).
- The number of combinations is the product of the numbers of values of all ranges. Keep \
each proposal within suggested_max_combinations combinations.
- "metric": one of {metrics}. return_over_drawdown prefers smooth results.
- "split": "mode" is one of {modes}. "none" picks the best combination on the whole window. \
"train_test" picks it on start..train_end and checks it once on the rest; give "train_end" \
strictly between the start and the end of the window (about 60-75 % into it). \
"walk_forward" picks on "train_days" days, checks on the next "test_days" days, then moves \
both forward by test_days until the end of the window; the number of rounds is about \
(window days - train_days) / test_days, and every round runs every combination, so keep \
combinations x rounds within suggested_max_combinations x 10. Give train_days and \
test_days (whole numbers, at least 2) only for walk_forward, and train_end only for \
train_test; leave the other fields out.
"""


def parse_answer(content: str, strategy_json: dict[str, Any]) -> tuple[Suggestion, ...]:
    """The proposals in a model answer, each checked against the strategy."""
    try:
        answer = json.loads(content)
    except ValueError:
        raise SuggestionError("the model answer is not valid JSON") from None
    items = answer.get("suggestions") if isinstance(answer, dict) else None
    if not isinstance(items, list) or not items:
        raise SuggestionError("the model answer has no 'suggestions' list")
    return tuple(_suggestion(item, strategy_json) for item in items)


def _suggestion(item: Any, strategy_json: dict[str, Any]) -> Suggestion:
    if not isinstance(item, dict):
        raise SuggestionError("a suggestion in the model answer is not an object")
    name, reason = item.get("name"), item.get("reason")
    if not isinstance(name, str) or not name.strip():
        raise SuggestionError("a suggestion in the model answer has no name")
    if not isinstance(reason, str):
        raise SuggestionError(f"suggestion {name!r} has no reason")
    if not isinstance(item.get("ranges"), dict):
        raise SuggestionError(f"suggestion {name!r} has no 'ranges' object")

    ranges, reasons = {}, {}
    for id_, range_spec in item["ranges"].items():
        if isinstance(range_spec, dict):
            if isinstance(range_spec.get("reason"), str):
                reasons[id_] = range_spec["reason"].strip()
            range_spec = {key: value for key, value in range_spec.items() if key != "reason"}
        ranges[id_] = range_spec
    spec: dict[str, Any] = {"ranges": ranges, "metric": item.get("metric")}
    errors = []
    split = item.get("split")
    mode = split.get("mode") if isinstance(split, dict) else None
    if mode == "train_test":
        spec["train_end"] = split.get("train_end")
    elif mode == "walk_forward":
        spec["walk_forward"] = {
            "train_days": split.get("train_days"),
            "test_days": split.get("test_days"),
        }
    elif mode != "none":
        errors.append(f"split.mode must be one of {', '.join(SPLIT_MODES)}; got {mode!r}")
    try:
        search.validate_spec({"strategy": strategy_json, **spec})
    except search.SearchSpecError as exc:
        errors += exc.errors
    return Suggestion(name.strip(), reason.strip(), spec, reasons, tuple(errors))


def suggestion_json(suggestion: Suggestion) -> dict[str, Any]:
    return {
        "name": suggestion.name,
        "reason": suggestion.reason,
        "spec": suggestion.spec,
        "reasons": suggestion.reasons,
        "errors": list(suggestion.errors),
    }
