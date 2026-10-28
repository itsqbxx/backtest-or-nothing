"""Strategy JSON format (schema_version 1), validated with pydantic v2.

See docs/strategy-schema.md for the format and validation rules. Validation never guesses:
unknown names are errors that list the allowed ones, and no field has a default.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from backtester.indicators import INDICATORS

SCHEMA_VERSION = 1
OPERATORS = ("above", "below", "crosses_above", "crosses_below")
# Candle intervals and how many candles each has per UTC day (every one divides a day).
CANDLES_PER_DAY = {
    "15m": 96,
    "30m": 48,
    "1h": 24,
    "2h": 12,
    "4h": 6,
    "6h": 4,
    "8h": 3,
    "12h": 2,
    "1d": 1,
}
TIMEFRAMES = tuple(CANDLES_PER_DAY)
# Largest position as a percent of equity. Above 100 % a position needs leverage, which is
# not modelled yet (roadmap); raising this limit needs leverage in the engine first.
MAX_POSITION_PCT = 100.0
# Most candles one backtest window may hold: every run stores its candles for the chart.
MAX_WINDOW_CANDLES = 50_000
DIRECTIONS = ("long",)
SIZING_TYPES = ("equity_pct", "risk_pct")

_SYMBOL_RE = re.compile(r"[A-Z0-9]{2,20}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


class StrategyValidationError(ValueError):
    """The strategy is invalid. ``errors`` lists every problem as 'path: message'."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("invalid strategy:\n" + "\n".join(f"  - {error}" for error in errors))


def _choice(value: str, allowed: tuple[str, ...], what: str, adjective: str = "unknown") -> str:
    if value not in allowed:
        raise ValueError(f"{adjective} {what} {value!r}; allowed: {', '.join(allowed)}")
    return value


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Operand(_Model):
    """``{"ind": "close"}``, ``{"ind": "sma"|"ema"|"rsi", "period": n}`` or ``{"value": x}``.

    A key that is absent is None; an explicit null is rejected.
    """

    ind: str | None = None
    period: Annotated[int, Field(ge=1)] | None = None
    value: float | None = None

    @field_validator("ind", "period", "value")
    @classmethod
    def _not_null(cls, value: Any, info: ValidationInfo) -> Any:
        if value is None:
            raise ValueError(f"'{info.field_name}' must not be null")
        return value

    @field_validator("ind")
    @classmethod
    def _known_indicator(cls, value: str) -> str:
        return _choice(value, INDICATORS, "indicator")

    @model_validator(mode="after")
    def _consistent_keys(self) -> Operand:
        if (self.ind is None) == (self.value is None):
            raise ValueError("an operand needs exactly one of 'ind' or 'value'")
        if self.value is not None and self.period is not None:
            raise ValueError("a constant 'value' takes no 'period'")
        if self.ind == "close" and self.period is not None:
            raise ValueError("'close' takes no 'period'")
        if self.ind not in (None, "close") and self.period is None:
            raise ValueError(f"{self.ind!r} requires 'period' (an integer >= 1)")
        return self

    def label(self) -> str:
        if self.value is not None:
            return f"{self.value:g}"
        return self.ind if self.period is None else f"{self.ind}({self.period})"


class Condition(_Model):
    left: Operand
    op: str
    right: Operand

    @field_validator("op")
    @classmethod
    def _known_operator(cls, value: str) -> str:
        return _choice(value, OPERATORS, "operator")


class Sizing(_Model):
    type: str
    value: Annotated[float, Field(gt=0)]

    @field_validator("type")
    @classmethod
    def _known_type(cls, value: str) -> str:
        return _choice(value, SIZING_TYPES, "sizing type")

    @model_validator(mode="after")
    def _equity_pct_at_most_100(self) -> Sizing:
        if self.type == "equity_pct" and self.value > 100:
            raise ValueError(f"equity_pct value must be at most 100, got {self.value:g}")
        return self


class Costs(_Model):
    fee_pct: Annotated[float, Field(ge=0)]
    slippage_pct: Annotated[float, Field(ge=0)]


class Strategy(_Model):
    schema_version: int
    asset: str
    timeframe: str
    start: date
    end: date
    direction: str
    entry: list[Condition]
    exit: list[Condition]
    sizing: Sizing
    stop_loss_pct: Annotated[float, Field(gt=0, lt=100)] | None
    take_profit_pct: Annotated[float, Field(gt=0)] | None
    costs: Costs
    initial_capital: Annotated[float, Field(gt=0)]

    @field_validator("schema_version")
    @classmethod
    def _supported_version(cls, value: int) -> int:
        if value != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {value}; supported: {SCHEMA_VERSION}")
        return value

    @field_validator("asset")
    @classmethod
    def _binance_symbol(cls, value: str) -> str:
        if not _SYMBOL_RE.fullmatch(value):
            raise ValueError(
                f"asset must be a Binance symbol in upper case, e.g. 'SOLUSDT'; got {value!r}"
            )
        return value

    @field_validator("timeframe")
    @classmethod
    def _supported_timeframe(cls, value: str) -> str:
        return _choice(value, TIMEFRAMES, "timeframe", adjective="unsupported")

    @field_validator("direction")
    @classmethod
    def _supported_direction(cls, value: str) -> str:
        return _choice(value, DIRECTIONS, "direction", adjective="unsupported")

    @field_validator("start", "end", mode="before")
    @classmethod
    def _iso_date(cls, value: Any) -> date:
        if isinstance(value, str) and _DATE_RE.fullmatch(value):
            return date.fromisoformat(value)
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        raise ValueError(f"must be a date written as 'YYYY-MM-DD', got {value!r}")

    @model_validator(mode="after")
    def _cross_field_rules(self) -> Strategy:
        problems = []
        if self.start >= self.end:
            problems.append(f"start {self.start} must be before end {self.end}")
        elif self.timeframe in CANDLES_PER_DAY:
            candles = ((self.end - self.start).days + 1) * CANDLES_PER_DAY[self.timeframe]
            if candles > MAX_WINDOW_CANDLES:
                problems.append(
                    f"the window holds {candles} {self.timeframe} candles, more than the "
                    f"maximum {MAX_WINDOW_CANDLES}; shorten the window or use a longer timeframe"
                )
        if not self.entry:
            problems.append("entry must contain at least one condition")
        if not self.exit and self.stop_loss_pct is None:
            problems.append("exit must contain at least one condition unless stop_loss_pct is set")
        if self.sizing.type == "risk_pct" and self.stop_loss_pct is None:
            problems.append("sizing type 'risk_pct' requires stop_loss_pct")
        elif self.sizing.type == "risk_pct":
            position_pct = self.sizing.value / self.stop_loss_pct * 100
            if position_pct > MAX_POSITION_PCT:
                problems.append(
                    f"risk_pct {_num(self.sizing.value)} with stop_loss_pct "
                    f"{_num(self.stop_loss_pct)} means a position of {_num(position_pct)}% of "
                    f"equity; above {_num(MAX_POSITION_PCT)}% needs leverage, which is not "
                    "supported"
                )
        if problems:
            raise ValueError("; ".join(problems))
        return self


def _num(value: float) -> str:
    """A number without a trailing '.0' (5, 2.5), for messages."""
    return f"{value:g}"


def parse_strategy(data: str | bytes | dict[str, Any]) -> Strategy:
    """Validate a strategy (JSON text or an already decoded dict) and return it.

    Raises StrategyValidationError listing every problem found.
    """
    if isinstance(data, str | bytes):
        try:
            data = json.loads(
                data, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant
            )
        except ValueError as exc:
            raise StrategyValidationError([f"invalid JSON: {exc}"]) from None
    if not isinstance(data, dict):
        raise StrategyValidationError(["a strategy must be a JSON object"])
    try:
        return Strategy.model_validate(data)
    except ValidationError as exc:
        raise StrategyValidationError([_format_error(error) for error in exc.errors()]) from None


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a valid number")


def _format_error(error: dict[str, Any]) -> str:
    path = ""
    for part in error["loc"]:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    message = error["msg"].removeprefix("Value error, ")
    return f"{path}: {message}" if path else message
