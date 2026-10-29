"""Parameter search: one strategy run over a grid of parameter values.

A search spec names a base strategy, a range for each parameter to vary, the metric that
picks the best combination, and optionally the last day of a training part. With
``train_end`` the grid runs on start..train_end only, and the best combination is run once
on the rest of the window (the test part), which the choice never saw.

No network here: the candles come in, and 1m candles (engine rule 19) come through the
``load_minutes`` callable, shared by every combination so each 1m candle is loaded once.
"""

from __future__ import annotations

import copy
import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pandas as pd

from backtester import data, pipeline
from backtester.engine import BacktestResult
from backtester.schema import (
    CANDLES_PER_DAY,
    Strategy,
    StrategyValidationError,
    parse_strategy,
)

# How much work one search may do, as combinations x window candles (decided with the user
# on 2026-10-29: at most about 5 minutes). The engine needs about 1 microsecond per candle
# (measured: 50 ms for 50 000 candles of 15m, 1.3 ms for 1 400 of 1d), so this is about
# 4-5 minutes on any interval; 1m candles for rule 19 come on top.
MAX_SEARCH_CANDLE_STEPS = 250_000_000
# Most combinations whatever the window: every one is stored and sent to the browser.
MAX_SEARCH_COMBINATIONS = 50_000
# Metrics that pick the best combination. return_over_drawdown = total return / |max
# drawdown|; it is undefined (None, ranked last) when there is no drawdown.
METRICS = ("total_return_pct", "return_over_drawdown")
# Values of a range are rounded to this many decimals, so 0.1 steps give 0.3, not 0.30000004.
_DECIMALS = 10

Progress = Callable[[int, int], None]


class SearchSpecError(ValueError):
    """The search spec is invalid. ``errors`` lists every problem."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("invalid search:\n" + "\n".join(f"  - {error}" for error in errors))


@dataclass(frozen=True)
class Parameter:
    """A number in the strategy that a search may vary.

    ``kind`` is "period" (an indicator period), "value" (a constant in conditions),
    "stop_loss_pct" or "take_profit_pct". A period or a constant used in several places
    is one parameter: ``places`` lists them as paths like ``entry[0].left``. ``indicator``
    is the indicator of a period, or the operand a constant is compared with (e.g.
    "rsi(14)", "close").
    """

    id: str
    kind: str
    current: float
    places: tuple[str, ...]
    indicator: str | None = None


@dataclass(frozen=True)
class Combination:
    params: dict[str, float]
    metrics: dict[str, Any] | None  # None when the combination could not run
    error: str | None = None


@dataclass(frozen=True)
class SearchResult:
    parameters: tuple[Parameter, ...]
    varied: tuple[str, ...]  # ids of the parameters with more than one value
    metric: str
    train: tuple[date, date]  # the window the grid ran on
    test: tuple[date, date] | None
    combinations: tuple[Combination, ...]  # in grid order
    best: int | None  # index into combinations; None when no combination ran
    test_metrics: dict[str, Any] | None  # the best combination on the test part
    data_sha256: str


def find_parameters(strategy: dict[str, Any]) -> tuple[Parameter, ...]:
    """The parameters of a strategy, in the order they first appear."""
    places: dict[tuple[str, ...], list[str]] = {}
    for side in ("entry", "exit"):
        for i, condition in enumerate(strategy[side]):
            for name, other in (("left", "right"), ("right", "left")):
                operand = condition[name]
                if operand.get("period") is not None:
                    key = ("period", operand["ind"], operand["period"])
                elif operand.get("value") is not None:
                    key = ("value", _label(condition[other]), operand["value"])
                else:
                    continue
                places.setdefault(key, []).append(f"{side}[{i}].{name}")
    parameters = []
    for (kind, ind, number), where in places.items():
        if kind == "period":
            parameters.append(Parameter(f"{ind}({number})", kind, number, tuple(where), ind))
        else:
            id_ = f"value {_num(number)} vs {ind}"
            parameters.append(Parameter(id_, kind, number, tuple(where), ind))
    for field in ("stop_loss_pct", "take_profit_pct"):
        if strategy.get(field) is not None:
            parameters.append(Parameter(field, field, strategy[field], (field,)))
    return tuple(parameters)


def range_values(spec: dict[str, Any], integer: bool) -> list[float]:
    """The values of a range {"from": a, "to": b, "step": s}: a, a+s, ... up to b."""
    start, stop, step = spec["from"], spec["to"], spec["step"]
    if step <= 0:
        raise ValueError("step must be greater than 0")
    if stop < start:
        raise ValueError("'to' must not be below 'from'")
    if integer and not all(float(v).is_integer() for v in (start, stop, step)):
        raise ValueError("a period range needs whole numbers")
    count = math.floor((stop - start) / step + 1e-9) + 1
    values = [round(start + i * step, _DECIMALS) for i in range(count)]
    return [int(v) for v in values] if integer else values


def validate_spec(spec: Any) -> tuple[Strategy, tuple[Parameter, ...], dict[str, list[float]]]:
    """Check a search spec; return the base strategy, its parameters and every value list.

    A parameter missing from ``ranges`` keeps its current value. Raises SearchSpecError.
    """
    if not isinstance(spec, dict):
        raise SearchSpecError(["a search must be a JSON object"])
    allowed = {"strategy", "ranges", "metric", "train_end"}
    errors = [
        f"unknown field {key!r}; allowed: {', '.join(sorted(allowed))}"
        for key in spec
        if key not in allowed
    ]
    errors += [f"{key} is required" for key in ("strategy", "ranges", "metric") if key not in spec]
    if errors:
        raise SearchSpecError(errors)
    try:
        strategy = parse_strategy(spec["strategy"])
    except StrategyValidationError as exc:
        raise SearchSpecError([f"strategy.{error}" for error in exc.errors]) from None
    parameters = find_parameters(spec["strategy"])
    by_id = {parameter.id: parameter for parameter in parameters}

    if spec["metric"] not in METRICS:
        errors.append(f"unknown metric {spec['metric']!r}; allowed: {', '.join(METRICS)}")
    ranges = spec["ranges"]
    values: dict[str, list[float]] = {p.id: [p.current] for p in parameters}
    if not isinstance(ranges, dict):
        errors.append("ranges must be an object of parameter ids")
        ranges = {}
    for id_, range_spec in ranges.items():
        if id_ not in by_id:
            errors.append(f"unknown parameter {id_!r}; this strategy has: {', '.join(by_id)}")
            continue
        try:
            if not isinstance(range_spec, dict) or set(range_spec) != {"from", "to", "step"}:
                raise ValueError("a range needs exactly 'from', 'to' and 'step'")
            if not all(_is_number(range_spec[key]) for key in range_spec):
                raise ValueError("'from', 'to' and 'step' must be numbers")
            values[id_] = range_values(range_spec, by_id[id_].kind == "period")
        except ValueError as exc:
            errors.append(f"ranges.{id_}: {exc}")

    count = math.prod(len(v) for v in values.values())
    limit = max_combinations(strategy)
    if count > limit:
        errors.append(
            f"the ranges give {count} combinations, more than the maximum "
            f"{limit}; use fewer values or larger steps"
        )
    train_end = spec.get("train_end")
    if train_end is not None:
        try:
            day = date.fromisoformat(train_end) if isinstance(train_end, str) else None
        except ValueError:
            day = None
        if day is None:
            errors.append(f"train_end must be a date written as 'YYYY-MM-DD', got {train_end!r}")
        elif not strategy.start < day < strategy.end:
            errors.append(
                f"train_end {day} must fall after the start {strategy.start} and before the "
                f"end {strategy.end}"
            )
    if errors:
        raise SearchSpecError(errors)
    return strategy, parameters, values


def max_combinations(strategy: Strategy) -> int:
    """Most combinations a search of this strategy may run: the work budget over the
    candles of its window, and never more than MAX_SEARCH_COMBINATIONS."""
    candles = ((strategy.end - strategy.start).days + 1) * CANDLES_PER_DAY[strategy.timeframe]
    return min(MAX_SEARCH_COMBINATIONS, MAX_SEARCH_CANDLE_STEPS // candles)


def strategy_with(base: dict[str, Any], parameters, params: dict[str, float]) -> dict[str, Any]:
    """A copy of the base strategy JSON with the given parameter values."""
    strategy = copy.deepcopy(base)
    for parameter in parameters:
        if parameter.id not in params:
            continue
        value = params[parameter.id]
        for place in parameter.places:
            if place in ("stop_loss_pct", "take_profit_pct"):
                strategy[place] = value
                continue
            side, rest = place.split("[", 1)
            index, name = rest.split("].")
            key = "period" if parameter.kind == "period" else "value"
            strategy[side][int(index)][name][key] = value
    return strategy


def run_search(
    spec: dict[str, Any],
    candles: pd.DataFrame,
    *,
    load_minutes: pipeline.MinuteLoader,
    progress: Progress | None = None,
) -> SearchResult:
    """Run every combination of the spec on ``candles`` (warmup plus the whole window).

    Raises SearchSpecError for an invalid spec; a combination that fails validation or
    cannot run is reported in its row instead.
    """
    strategy, parameters, values = validate_spec(spec)
    train_end = spec.get("train_end")
    train = (strategy.start, date.fromisoformat(train_end) if train_end else strategy.end)
    test = (train[1] + timedelta(days=1), strategy.end) if train_end else None
    loader = _MinuteCache(load_minutes)
    ids = list(values)
    grid = list(itertools.product(*(values[id_] for id_ in ids)))

    combinations = []
    for done, point in enumerate(grid, start=1):
        params = dict(zip(ids, point, strict=True))
        combinations.append(_run_one(spec["strategy"], parameters, params, train, candles, loader))
        if progress is not None:
            progress(done, len(grid))

    best = _best(combinations, spec["metric"])
    test_metrics = None
    if test is not None and best is not None:
        tested = _run_one(
            spec["strategy"], parameters, combinations[best].params, test, candles, loader
        )
        test_metrics = tested.metrics if tested.error is None else {"error": tested.error}
    return SearchResult(
        parameters=parameters,
        varied=tuple(id_ for id_ in ids if len(values[id_]) > 1),
        metric=spec["metric"],
        train=train,
        test=test,
        combinations=tuple(combinations),
        best=best,
        test_metrics=test_metrics,
        data_sha256=loader.data_sha256(candles),
    )


def metric_value(metrics: dict[str, Any], metric: str) -> float | None:
    if metric == "return_over_drawdown":
        drawdown = metrics["max_drawdown_pct"]
        return None if drawdown == 0 else metrics["total_return_pct"] / abs(drawdown)
    return metrics[metric]


def _run_one(base, parameters, params, window, candles, loader) -> Combination:
    strategy_json = strategy_with(base, parameters, params)
    strategy_json["start"], strategy_json["end"] = str(window[0]), str(window[1])
    try:
        strategy = parse_strategy(strategy_json)
        backtest = pipeline.run_with_minutes(strategy, candles, load_minutes=loader)
    except StrategyValidationError as exc:
        return Combination(params, None, "; ".join(exc.errors))
    except ValueError as exc:
        return Combination(params, None, str(exc))
    return Combination(params, _metrics(backtest.result))


def _metrics(result: BacktestResult) -> dict[str, Any]:
    metrics = {
        "total_return_pct": result.total_return_pct,
        "max_drawdown_pct": result.max_drawdown_pct,
        "num_trades": result.num_trades,
        "buy_and_hold_pct": result.buy_and_hold_pct,
    }
    metrics["return_over_drawdown"] = metric_value(metrics, "return_over_drawdown")
    return metrics


def _best(combinations: list[Combination], metric: str) -> int | None:
    """The combination with the highest metric; the first one in grid order on a tie."""
    best, best_value = None, None
    for i, combination in enumerate(combinations):
        if combination.metrics is None:
            continue
        value = combination.metrics[metric]
        if best is None or (value is not None and (best_value is None or value > best_value)):
            best, best_value = i, value
    return best


class _MinuteCache:
    """Loads each 1m candle group once for the whole search."""

    def __init__(self, load_minutes: pipeline.MinuteLoader):
        self._load = load_minutes
        self.minutes: dict[pd.Timestamp, pd.DataFrame] = {}

    def __call__(self, symbol: str, timeframe: str, open_times: list[pd.Timestamp]):
        missing = [t for t in open_times if t not in self.minutes]
        if missing:
            self.minutes.update(self._load(symbol, timeframe, missing))
        return {t: self.minutes[t] for t in open_times}

    def data_sha256(self, candles: pd.DataFrame) -> str:
        if not self.minutes:
            return data.candles_sha256(candles)
        ordered = [self.minutes[t] for t in sorted(self.minutes)]
        return data.candles_sha256(pd.concat([candles, *ordered]))


def _label(operand: dict[str, Any]) -> str:
    if operand.get("period") is not None:
        return f"{operand['ind']}({operand['period']})"
    if operand.get("value") is not None:
        return _num(operand["value"])
    return operand["ind"]


def _num(value: float) -> str:
    return f"{value:g}"


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def result_json(result: SearchResult) -> dict[str, Any]:
    """The whole result as JSON: every combination, the best one and the test part."""
    return {
        "parameters": [
            {
                "id": p.id,
                "kind": p.kind,
                "current": p.current,
                "places": list(p.places),
                "indicator": p.indicator,
            }
            for p in result.parameters
        ],
        "varied": list(result.varied),
        "metric": result.metric,
        "train": [str(day) for day in result.train],
        "test": None if result.test is None else [str(day) for day in result.test],
        "combinations": [
            {"params": c.params, "metrics": c.metrics, "error": c.error}
            for c in result.combinations
        ],
        "best": result.best,
        "test_metrics": result.test_metrics,
    }


def summary_json(result: SearchResult) -> dict[str, Any]:
    """The headline of a result, for the history list: the best combination and the test."""
    best = None if result.best is None else result.combinations[result.best]
    return {
        "metric": result.metric,
        "combinations": len(result.combinations),
        "failed": sum(1 for c in result.combinations if c.error is not None),
        "best": None if best is None else {"params": best.params, "metrics": best.metrics},
        "test_metrics": result.test_metrics,
    }
