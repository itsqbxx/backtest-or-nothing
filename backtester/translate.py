"""Strategy text (any language) -> draft strategy JSON, through the DeepSeek platform API.

The language model only proposes JSON. It must leave out every value the text does not state;
``missing_fields`` lists those, and the draft still has to pass ``schema.parse_strategy``.
The read-back the user approves comes from ``describe.py``, never from the model.

Besides ``data.py`` (Binance), this is the only module in the package that uses the network:
``chat_json`` is also the DeepSeek call behind ``suggest.py``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import httpx

from backtester.indicators import INDICATORS
from backtester.schema import (
    DIRECTIONS,
    OPERATORS,
    SCHEMA_VERSION,
    SIZING_TYPES,
    TIMEFRAMES,
    Costs,
    Sizing,
    Strategy,
)

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-flash"
API_KEY_ENV = "DEEPSEEK_API_KEY"
REQUEST_TIMEOUT_S = 60.0
MAX_TEXT_CHARS = 2000
MAX_OUTPUT_TOKENS = 2000
# Thinking mode ignores temperature; with it disabled, temperature 0 keeps answers repeatable.
THINKING = "disabled"
TEMPERATURE = 0.0

# Fields of the strategy the model fills from the text. schema_version is set by this module.
_NESTED_FIELDS = {"sizing": tuple(Sizing.model_fields), "costs": tuple(Costs.model_fields)}
_TOP_FIELDS = tuple(name for name in Strategy.model_fields if name != "schema_version")
# Settings a --base file may supply; the trading rules always come from the text.
BASE_FIELDS = tuple(name for name in _TOP_FIELDS if name not in ("entry", "exit"))


class TranslationError(Exception):
    """The text could not be translated: bad input, API error or an unusable model answer."""


@dataclass(frozen=True)
class Translation:
    """A draft strategy: only the fields the text states, plus what the model reported.

    ``draft`` is not validated yet; ``missing`` lists the fields it lacks (dotted for nested
    ones, e.g. ``costs.slippage_pct``); ``assumptions`` are interpretations the model made
    (e.g. "SOL" read as SOLUSDT); ``unsupported`` are parts of the text the schema cannot
    express.
    """

    draft: dict[str, Any]
    missing: tuple[str, ...]
    assumptions: tuple[str, ...]
    unsupported: tuple[str, ...]


def translate(
    text: str, *, api_key: str | None = None, client: httpx.Client | None = None
) -> Translation:
    """Ask the language model to turn ``text`` into a draft strategy.

    ``api_key`` defaults to the ``DEEPSEEK_API_KEY`` environment variable. ``client`` exists
    for tests. Raises ``TranslationError``.
    """
    text = text.strip()
    if not text:
        raise TranslationError("the strategy text is empty")
    if len(text) > MAX_TEXT_CHARS:
        raise TranslationError(
            f"the strategy text has {len(text)} characters; the limit is {MAX_TEXT_CHARS}"
        )
    content = chat_json(
        system_prompt(),
        text,
        max_tokens=MAX_OUTPUT_TOKENS,
        cut_off_hint="shorten the text",
        api_key=api_key,
        client=client,
    )
    return _parse_answer(content)


def chat_json(
    system: str,
    user: str,
    *,
    max_tokens: int,
    cut_off_hint: str = "",
    api_key: str | None = None,
    client: httpx.Client | None = None,
) -> str:
    """One DeepSeek chat request whose answer must be a JSON object; returns the answer text.

    ``api_key`` defaults to the ``DEEPSEEK_API_KEY`` environment variable; ``cut_off_hint``
    ends the error for an answer cut off at ``max_tokens``. Raises ``TranslationError``.
    """
    key = api_key if api_key is not None else os.environ.get(API_KEY_ENV)
    if not key:
        raise TranslationError(f"no DeepSeek API key: set the {API_KEY_ENV} environment variable")

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
        "thinking": {"type": THINKING},
        "temperature": TEMPERATURE,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {key}"}
    try:
        if client is not None:
            response = client.post(DEEPSEEK_URL, json=payload, headers=headers)
        else:
            with httpx.Client(timeout=REQUEST_TIMEOUT_S) as own_client:
                response = own_client.post(DEEPSEEK_URL, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise TranslationError(f"DeepSeek API request failed: {exc}") from None
    if response.status_code != 200:
        raise TranslationError(
            f"DeepSeek API error: HTTP {response.status_code}: {_error_detail(response)}"
        )
    return _message_content(response, max_tokens, cut_off_hint)


def missing_fields(draft: dict[str, Any]) -> tuple[str, ...]:
    """Strategy fields absent from ``draft``, in schema order; nested ones as ``costs.fee_pct``."""
    missing = []
    for name in _TOP_FIELDS:
        if name not in draft:
            missing.append(name)
        elif name in _NESTED_FIELDS and isinstance(draft[name], dict):
            missing += [f"{name}.{sub}" for sub in _NESTED_FIELDS[name] if sub not in draft[name]]
    return tuple(missing)


def fill_missing(
    draft: dict[str, Any], base: dict[str, Any]
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Fill the fields missing from ``draft`` with the values in ``base``.

    Values the text states always win; ``base`` only fills gaps. ``base`` holds settings
    (any of ``BASE_FIELDS``), never the trading rules. Returns the completed draft and the
    filled fields, dotted for nested ones. Raises ``TranslationError`` for an invalid base.
    """
    if not isinstance(base, dict):
        raise TranslationError("the base settings must be a JSON object")
    unknown = [key for key in base if key not in BASE_FIELDS]
    if unknown:
        raise TranslationError(
            f"the base settings cannot contain {', '.join(map(repr, unknown))}; "
            f"allowed: {', '.join(BASE_FIELDS)}"
        )
    merged = dict(draft)
    filled = []
    for field in missing_fields(draft):
        top, _, sub = field.partition(".")
        if not sub and top in base:
            merged[top] = base[top]
        elif sub and isinstance(base.get(top), dict) and sub in base[top]:
            merged[top] = {**merged[top], sub: base[top][sub]}
        else:
            continue
        filled.append(field)
    return merged, tuple(filled)


def system_prompt() -> str:
    """Instructions for the model, with the allowed names and the strategy JSON schema."""
    schema = Strategy.model_json_schema()
    schema["properties"].pop("schema_version", None)
    schema["required"] = [name for name in schema["required"] if name != "schema_version"]
    return _PROMPT.format(
        indicators=", ".join(INDICATORS),
        operators=", ".join(OPERATORS),
        timeframes=", ".join(TIMEFRAMES),
        directions=", ".join(DIRECTIONS),
        sizing_types=", ".join(SIZING_TYPES),
        schema=json.dumps(schema, ensure_ascii=False),
    )


_PROMPT = """\
You translate a trading strategy described in natural language (any language) into JSON for a \
backtesting engine. Answer with one JSON object and nothing else:
{{"strategy": {{...}}, "assumptions": [...], "unsupported": [...]}}

Rules for "strategy" (its JSON schema is at the end):
- Include only the fields whose values the text states. Leave a field out when the text does \
not give its value; never fill it with a typical or default value. The user fills in missing \
fields later. This also applies inside "costs" and "sizing".
- Leave out "schema_version"; the program sets it.
- Always include "entry" and "exit", built only from conditions in the text; use an empty list \
when the text gives none. Entry conditions are combined with AND, exit conditions with OR.
- Allowed indicators: {indicators}. Allowed operators: {operators}. Allowed timeframes: \
{timeframes}. Allowed directions: {directions}. Sizing types: {sizing_types}.
- "timeframe" only when the text names the candle interval (e.g. "daily candles" is "1d", \
"4-hour candles" is "4h", "15-minute chart" is "15m"); an interval not in the allowed list \
(e.g. weekly, 5 minutes) goes to "unsupported". "direction" only when the text says long or \
short, or implies it (e.g. "buy ... sell" means long); say so in "assumptions" when it is implied.
- Percentages are in percent units: 0.1 means 0.1 %.
- "asset" is a Binance spot symbol in upper case. If the text names only a coin (e.g. "SOL"), \
use its USDT pair ("SOLUSDT") and say so in "assumptions".
- "start" and "end" only from calendar dates written in the text, as "YYYY-MM-DD". A relative \
period (e.g. "the last 3 years") goes to "unsupported".
- "stop_loss_pct" and "take_profit_pct": include a number when the text gives one, null when \
the text says there is none, and leave them out otherwise. They are percent distances from \
the entry price; a trailing stop, or a stop given as a price or an indicator, goes to \
"unsupported".
- "sizing": "equity_pct" when the text says how much of the capital goes into a position \
(e.g. "invest 50% of the capital"); "risk_pct" when it says how much of the capital a \
stop-out may lose (e.g. "risk 1% of the capital per trade").

"assumptions": every interpretation you made that the text does not state literally, as short \
sentences in the language of the text.
"unsupported": every part of the text that the schema cannot express (e.g. another indicator, \
short selling, a relative date range), as short quotes or descriptions in the language of the \
text. Never approximate an unsupported rule with a supported one.

Example. Text: "Buy BTC when the close crosses above EMA 50, sell when the close is below \
EMA 50. Fee 0.1%." Answer:
{{"strategy": {{"asset": "BTCUSDT", "entry": [{{"left": {{"ind": "close"}}, \
"op": "crosses_above", "right": {{"ind": "ema", "period": 50}}}}], "exit": [{{"left": \
{{"ind": "close"}}, "op": "below", "right": {{"ind": "ema", "period": 50}}}}], \
"costs": {{"fee_pct": 0.1}}}}, "assumptions": ["BTC read as the BTCUSDT pair."], \
"unsupported": []}}

JSON schema of "strategy":
{schema}
"""


def _message_content(response: httpx.Response, max_tokens: int, cut_off_hint: str) -> str:
    try:
        choice = response.json()["choices"][0]
        finish_reason = choice.get("finish_reason")
        content = choice["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise TranslationError("DeepSeek API returned an unexpected response format") from None
    if finish_reason == "length":
        hint = f"; {cut_off_hint}" if cut_off_hint else ""
        raise TranslationError(f"the model answer was cut off at max_tokens={max_tokens}{hint}")
    if finish_reason != "stop":
        raise TranslationError(
            f"the model stopped without an answer (finish_reason={finish_reason!r})"
        )
    if not isinstance(content, str) or not content.strip():
        raise TranslationError("the model returned an empty answer; try again or rephrase the text")
    return content


def _parse_answer(content: str) -> Translation:
    try:
        answer = json.loads(content)
    except ValueError:
        raise TranslationError("the model answer is not valid JSON") from None
    if not isinstance(answer, dict) or not isinstance(answer.get("strategy"), dict):
        raise TranslationError("the model answer has no 'strategy' object")
    lists = {}
    for name in ("assumptions", "unsupported"):
        value = answer.get(name)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise TranslationError(f"the model answer has no '{name}' list of strings")
        lists[name] = tuple(value)
    fields = {key: value for key, value in answer["strategy"].items() if key != "schema_version"}
    draft = {"schema_version": SCHEMA_VERSION, **fields}
    return Translation(draft, missing_fields(draft), lists["assumptions"], lists["unsupported"])


def _error_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        return str(payload["error"].get("message", response.text))
    return response.text
