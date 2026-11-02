"""Parameter search: one strategy run over a grid of parameter values.

A search spec names a base strategy, a range for each parameter to vary, the metric that
picks the best combination, and optionally the last day of a training part. With
``train_end`` the grid runs on start..train_end only, and the best combination is run once
on the rest of the window (the test part), which the choice never saw. With
``walk_forward`` the split is repeated on rolling windows (see ``walk_forward_rounds``) and
the test parts are joined into one result.

No network here: the candles come in, and 1m candles (engine rule 19) come through the
``load_minutes`` callable, shared by every combination so each 1m candle is loaded once
(once per worker process when the search runs in several, see ``SEARCH_WORKERS``).
"""

from __future__ import annotations

import concurrent.futures
import copy
import itertools
import math
import multiprocessing
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pandas as pd

from backtester import data, metrics, pipeline
from backtester.engine import BacktestResult
from backtester.schema import (
    CANDLES_PER_DAY,
    Strategy,
    StrategyValidationError,
    parse_strategy,
)

# How much work one search may do, as backtests x (window candles + SEARCH_OVERHEAD_CANDLES)
# (decided with the user: at most about 5 minutes). Measured on the server (Intel N150) on
# 2026-11-02: one backtest costs about 1.7 ms plus 0.42 microseconds per candle (2.2 ms on
# 1 096 candles of 1d, 22.4 ms on 49 824 candles of 15m), so the budget is about 4-4.5
# minutes on any interval; 1m candles for rule 19 come on top.
MAX_SEARCH_CANDLE_STEPS = 600_000_000
# The fixed cost of one backtest, in candles (1.7 ms / 0.42 microseconds).
SEARCH_OVERHEAD_CANDLES = 4000
# Most combinations whatever the window: every one is stored and sent to the browser
# (about 250 bytes each, 25 MB at the limit before compression).
MAX_SEARCH_COMBINATIONS = 100_000
# Metrics that pick the best combination. return_over_drawdown = total return / |max
# drawdown|; it is undefined (None, ranked last) when there is no drawdown.
METRICS = ("total_return_pct", "return_over_drawdown")
# Values of a range are rounded to this many decimals, so 0.1 steps give 0.3, not 0.30000004.
_DECIMALS = 10


def _usable_cpus() -> int:
    if hasattr(os, "process_cpu_count"):  # Python 3.13: the cores this process may use
        return os.process_cpu_count() or 1
    return os.cpu_count() or 1


# Worker processes that run the combinations of one search (decided with the user on
# 2026-11-02): every core but one, so the site and normal backtests always keep a core; 3 on
# the server's 4 cores. Separate processes, not threads: the engine is Python code, and the
# GIL runs only one thread of a process at a time. The results do not depend on it.
SEARCH_WORKERS = max(1, _usable_cpus() - 1)
# The workers run at this lower priority (Unix `nice`; not available on Windows), so the
# site still comes first when other programs keep the free core busy.
SEARCH_NICE = 10
# At most this many combinations per task sent to a worker: small enough for an even load
# and a smooth progress bar, large enough that sending a task costs little.
_CHUNK_MAX = 50
# A smaller search runs in the calling process: starting the worker processes takes about
# 1-2 s, more than this much work (in the units of MAX_SEARCH_CANDLE_STEPS, about 2 s).
SEARCH_PARALLEL_MIN_STEPS = 5_000_000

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
class Round:
    """One walk-forward round: the grid on ``train``, its best combination on ``test``."""

    train: tuple[date, date]
    test: tuple[date, date]
    best: Combination | None  # None when no combination could run on the training part
    test_metrics: dict[str, Any] | None  # {"error": ...} when the test part could not run


@dataclass(frozen=True)
class WalkForwardResult:
    parameters: tuple[Parameter, ...]
    varied: tuple[str, ...]
    metric: str
    train_days: int
    test_days: int
    combinations: int  # combinations per round
    rounds: tuple[Round, ...]
    # The test parts joined: each round starts with the equity the previous one ended with.
    # None when a round has no result.
    metrics: dict[str, Any] | None
    equity: pd.Series | None
    data_sha256: str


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
    allowed = {"strategy", "ranges", "metric", "train_end", "walk_forward"}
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

    walk_forward = spec.get("walk_forward")
    rounds = None
    if walk_forward is not None:
        try:
            rounds = _walk_forward_spec(walk_forward, strategy)
        except ValueError as exc:
            errors.append(f"walk_forward: {exc}")
        if spec.get("train_end") is not None:
            errors.append("use either train_end or walk_forward, not both")

    count = math.prod(len(v) for v in values.values())
    limit = max_combinations(strategy, walk_forward if rounds else None)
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


def max_combinations(strategy: Strategy, walk_forward: dict[str, int] | None = None) -> int:
    """Most combinations a search of this strategy may run: the work budget over the cost
    of one combination (with walk-forward: one backtest per round on its training part,
    since each round runs the whole grid), and never more than MAX_SEARCH_COMBINATIONS."""
    per_day = CANDLES_PER_DAY[strategy.timeframe]
    if walk_forward is None:
        cost = ((strategy.end - strategy.start).days + 1) * per_day + SEARCH_OVERHEAD_CANDLES
    else:
        rounds = walk_forward_rounds(
            strategy.start, strategy.end, walk_forward["train_days"], walk_forward["test_days"]
        )
        cost = len(rounds) * (walk_forward["train_days"] * per_day + SEARCH_OVERHEAD_CANDLES)
    return min(MAX_SEARCH_COMBINATIONS, MAX_SEARCH_CANDLE_STEPS // cost)


def walk_forward_rounds(
    start: date, end: date, train_days: int, test_days: int
) -> list[tuple[tuple[date, date], tuple[date, date]]]:
    """The (train, test) windows of a walk-forward over start..end.

    The training part has a fixed length and rolls forward by ``test_days`` each round
    (decided with the user on 2026-11-02), so the test parts follow each other without a
    gap from start + train_days to end. The last test part ends at ``end`` and may be
    shorter; a single day left over joins the last test part, because a backtest needs at
    least two days.
    """
    rounds = []
    train_start = start
    while True:
        train_end = train_start + timedelta(days=train_days - 1)
        test_start = train_end + timedelta(days=1)
        if test_start >= end:
            return rounds
        test_end = min(test_start + timedelta(days=test_days - 1), end)
        if (end - test_end).days == 1:
            test_end = end
        rounds.append(((train_start, train_end), (test_start, test_end)))
        if test_end == end:
            return rounds
        train_start += timedelta(days=test_days)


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
    workers: int | None = None,
) -> SearchResult:
    """Run every combination of the spec on ``candles`` (warmup plus the whole window).

    ``workers`` None runs the combinations in this process; a number runs them in that many
    worker processes at a lower priority (``load_minutes`` must then be a module-level
    function, since it is sent to them). Raises SearchSpecError for an invalid spec; a
    combination that fails validation or cannot run is reported in its row instead.
    """
    if spec.get("walk_forward") is not None:
        raise ValueError("a walk-forward spec runs with run_walk_forward")
    strategy, parameters, values = validate_spec(spec)
    train_end = spec.get("train_end")
    train = (strategy.start, date.fromisoformat(train_end) if train_end else strategy.end)
    test = (train[1] + timedelta(days=1), strategy.end) if train_end else None
    loader = _MinuteCache(load_minutes)
    ids = list(values)
    grid = list(itertools.product(*(values[id_] for id_ in ids)))

    workers = _workers_for(workers, strategy, [train], len(grid))
    combinations = _run_grids(
        spec["strategy"], parameters, ids, grid, [train], candles, loader, workers, progress
    )[0]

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


def run_walk_forward(
    spec: dict[str, Any],
    candles: pd.DataFrame,
    *,
    load_minutes: pipeline.MinuteLoader,
    progress: Progress | None = None,
    workers: int | None = None,
) -> WalkForwardResult:
    """Run the grid on the training part of every round and the best combination of each
    round on its test part; join the test parts. ``workers`` as in run_search. Raises
    SearchSpecError for an invalid spec.
    """
    strategy, parameters, values = validate_spec(spec)
    walk_forward = spec.get("walk_forward")
    if walk_forward is None:
        raise ValueError("a spec without walk_forward runs with run_search")
    windows = walk_forward_rounds(
        strategy.start, strategy.end, walk_forward["train_days"], walk_forward["test_days"]
    )
    loader = _MinuteCache(load_minutes)
    ids = list(values)
    grid = list(itertools.product(*(values[id_] for id_ in ids)))
    trains = [train for train, _ in windows]
    workers = _workers_for(workers, strategy, trains, len(grid))
    grids = _run_grids(
        spec["strategy"],
        parameters,
        ids,
        grid,
        trains,
        candles,
        loader,
        workers,
        progress,
    )

    rounds, tested = [], []
    for (train, test), combinations in zip(windows, grids, strict=True):
        best = _best(combinations, spec["metric"])
        if best is None:
            rounds.append(Round(train, test, None, None))
            tested.append(None)
            continue
        combination, result = _run_window(
            spec["strategy"], parameters, combinations[best].params, test, candles, loader
        )
        test_metrics = (
            combination.metrics if combination.error is None else {"error": combination.error}
        )
        rounds.append(Round(train, test, combinations[best], test_metrics))
        tested.append(result)

    joined_metrics, equity = None, None
    if all(result is not None for result in tested):
        equity = _joined_equity(tested, strategy.initial_capital)
        first, last = windows[0][1][0], windows[-1][1][1]
        index = candles.index
        in_tests = (index >= pd.Timestamp(first, tz="UTC")) & (
            index < pd.Timestamp(last + timedelta(days=1), tz="UTC")
        )
        joined_metrics = {
            "total_return_pct": metrics.total_return_pct(
                float(equity.iloc[-1]), strategy.initial_capital
            ),
            "max_drawdown_pct": metrics.max_drawdown_pct(equity),
            "num_trades": sum(result.num_trades for result in tested),
            "buy_and_hold_pct": metrics.buy_and_hold_pct(candles.loc[in_tests, "close"]),
        }
        joined_metrics["return_over_drawdown"] = metric_value(
            joined_metrics, "return_over_drawdown"
        )
    return WalkForwardResult(
        parameters=parameters,
        varied=tuple(id_ for id_ in ids if len(values[id_]) > 1),
        metric=spec["metric"],
        train_days=walk_forward["train_days"],
        test_days=walk_forward["test_days"],
        combinations=len(grid),
        rounds=tuple(rounds),
        metrics=joined_metrics,
        equity=equity,
        data_sha256=loader.data_sha256(candles),
    )


def _joined_equity(results: list[BacktestResult], initial_capital: float) -> pd.Series:
    """The equity curves of the test parts, each scaled to start where the previous ended."""
    parts, scale = [], 1.0
    for result in results:
        parts.append(result.equity * scale)
        scale *= result.final_equity / initial_capital
    return pd.concat(parts)


def _walk_forward_spec(walk_forward: Any, strategy: Strategy) -> list:
    if not isinstance(walk_forward, dict) or set(walk_forward) != {"train_days", "test_days"}:
        raise ValueError("needs exactly 'train_days' and 'test_days'")
    for key in ("train_days", "test_days"):
        value = walk_forward[key]
        if not isinstance(value, int) or isinstance(value, bool) or value < 2:
            raise ValueError(f"{key} must be a whole number of days, at least 2")
    rounds = walk_forward_rounds(
        strategy.start, strategy.end, walk_forward["train_days"], walk_forward["test_days"]
    )
    if not rounds:
        days = (strategy.end - strategy.start).days + 1
        raise ValueError(
            f"train_days {walk_forward['train_days']} leaves no test part in the {days}-day window"
        )
    return rounds


def metric_value(metrics: dict[str, Any], metric: str) -> float | None:
    if metric == "return_over_drawdown":
        drawdown = metrics["max_drawdown_pct"]
        return None if drawdown == 0 else metrics["total_return_pct"] / abs(drawdown)
    return metrics[metric]


def _workers_for(workers, strategy, windows, combinations) -> int | None:
    """``workers``, or None when the search is too small to repay starting them."""
    if workers is None:
        return None
    per_day = CANDLES_PER_DAY[strategy.timeframe]
    work = combinations * sum(
        ((end - start).days + 1) * per_day + SEARCH_OVERHEAD_CANDLES for start, end in windows
    )
    return workers if work >= SEARCH_PARALLEL_MIN_STEPS else None


def _run_grids(
    base, parameters, ids, grid, windows, candles, loader, workers, progress
) -> list[list[Combination]]:
    """Every combination of ``grid`` on every window, in grid order for each window."""
    total = len(windows) * len(grid)
    done = 0
    if workers is None:
        results = []
        for window in windows:
            combinations = []
            for point in grid:
                params = dict(zip(ids, point, strict=True))
                combinations.append(_run_one(base, parameters, params, window, candles, loader))
                done += 1
                if progress is not None:
                    progress(done, total)
            results.append(combinations)
        return results

    size = max(1, min(_CHUNK_MAX, math.ceil(len(grid) / (workers * 4))))
    workers = min(workers, len(windows) * math.ceil(len(grid) / size))  # no idle process
    results = [[None] * len(grid) for _ in windows]
    # "spawn" starts clean processes; forking the server, which runs threads, could copy a
    # lock some other thread holds and hang the worker.
    context = multiprocessing.get_context("spawn")
    with concurrent.futures.ProcessPoolExecutor(
        workers, mp_context=context, initializer=_init_worker, initargs=(candles, loader._load)
    ) as pool:
        tasks = {
            pool.submit(_run_chunk, base, parameters, ids, grid[start : start + size], window): (
                w,
                start,
            )
            for w, window in enumerate(windows)
            for start in range(0, len(grid), size)
        }
        try:
            for task in concurrent.futures.as_completed(tasks):
                combinations, minutes = task.result()
                w, start = tasks[task]
                results[w][start : start + len(combinations)] = combinations
                loader.minutes.update(minutes)
                done += len(combinations)
                if progress is not None:
                    progress(done, total)
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise
    return results


# The state of a worker process: its copy of the candles and its own 1m candle cache.
_worker: dict[str, Any] = {}


def _init_worker(candles: pd.DataFrame, load_minutes: pipeline.MinuteLoader) -> None:
    if hasattr(os, "nice"):
        os.nice(SEARCH_NICE)
    _worker["candles"] = candles
    _worker["loader"] = _MinuteCache(load_minutes)


def _run_chunk(base, parameters, ids, points, window):
    """Run some combinations in a worker; also return the 1m candles it loaded for them, so
    the search knows every candle it used."""
    loader = _worker["loader"]
    known = set(loader.minutes)
    combinations = [
        _run_one(
            base, parameters, dict(zip(ids, point, strict=True)), window, _worker["candles"], loader
        )
        for point in points
    ]
    return combinations, {t: m for t, m in loader.minutes.items() if t not in known}


def _run_one(base, parameters, params, window, candles, loader) -> Combination:
    return _run_window(base, parameters, params, window, candles, loader)[0]


def _run_window(
    base, parameters, params, window, candles, loader
) -> tuple[Combination, BacktestResult | None]:
    strategy_json = strategy_with(base, parameters, params)
    strategy_json["start"], strategy_json["end"] = str(window[0]), str(window[1])
    try:
        strategy = parse_strategy(strategy_json)
        backtest = pipeline.run_with_minutes(strategy, candles, load_minutes=loader)
    except StrategyValidationError as exc:
        return Combination(params, None, "; ".join(exc.errors)), None
    except ValueError as exc:
        return Combination(params, None, str(exc)), None
    return Combination(params, _metrics(backtest.result)), backtest.result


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


def _parameters_json(parameters: tuple[Parameter, ...]) -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "kind": p.kind,
            "current": p.current,
            "places": list(p.places),
            "indicator": p.indicator,
        }
        for p in parameters
    ]


def result_json(result: SearchResult) -> dict[str, Any]:
    """The whole result as JSON: every combination, the best one and the test part."""
    return {
        "parameters": _parameters_json(result.parameters),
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


def walk_forward_json(result: WalkForwardResult) -> dict[str, Any]:
    """A walk-forward result as JSON: every round and the joined test parts.

    ``equity`` is {"time": candle open time in Unix seconds, "value": equity} for every
    close of the tests, as in a run result.
    """
    equity = None
    if result.equity is not None:
        seconds = result.equity.index.as_unit("s").asi8.tolist()
        values = result.equity.tolist()
        equity = [{"time": t, "value": v} for t, v in zip(seconds, values, strict=True)]
    return {
        "parameters": _parameters_json(result.parameters),
        "varied": list(result.varied),
        "metric": result.metric,
        "walk_forward": {"train_days": result.train_days, "test_days": result.test_days},
        "combinations": result.combinations,
        "rounds": [
            {
                "train": [str(day) for day in r.train],
                "test": [str(day) for day in r.test],
                "best": None
                if r.best is None
                else {"params": r.best.params, "metrics": r.best.metrics},
                "test_metrics": r.test_metrics,
            }
            for r in result.rounds
        ],
        "metrics": result.metrics,
        "equity": equity,
    }


def walk_forward_summary_json(result: WalkForwardResult) -> dict[str, Any]:
    """The headline of a walk-forward result, for the history list."""
    return {
        "metric": result.metric,
        "walk_forward": {"train_days": result.train_days, "test_days": result.test_days},
        "combinations": result.combinations,
        "rounds": len(result.rounds),
        "metrics": result.metrics,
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
