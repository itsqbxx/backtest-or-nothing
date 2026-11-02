"""HTTP API (FastAPI) in front of the translator, the read-back and the engine.

Run it with:

    python -m uvicorn backtester.api:create_app --factory --port 8000

Every strategy goes through ``schema.parse_strategy``; the Polish read-back comes from
``describe.py``; every backtest is stored in the run history. A complete translation
(/api/parse) is run at once and stored unapproved; /api/backtest and /api/runs/{id}/approve
store the user's approval. Times in responses are UNIX seconds (UTC), the format the chart
library expects.

A parameter search (/api/searches) is stored queued and run on one background thread, one
search at a time; its progress and result are read from the database.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from backtester import data, pipeline
from backtester import search as searching
from backtester import suggest as suggester
from backtester import translate as translator
from backtester.describe import describe
from backtester.engine import ENGINE_VERSION, WARMUP_BARS, BacktestResult
from backtester.schema import Strategy, StrategyValidationError, parse_strategy
from backtester.storage import (
    DEFAULT_DB_PATH,
    MAX_LIST_LIMIT,
    Run,
    RunStore,
    RunSummary,
    Search,
    SearchSummary,
    StorageError,
)

# Settings that /api/parse fills in when the text leaves them out; the response names every
# field taken from here, and the frontend shows them as editable.
DEFAULT_SETTINGS_PATH = Path("examples") / "settings" / "base.json"
# The frontend: static HTML / CSS / JavaScript, served at /.
WEB_DIR = Path(__file__).resolve().parent / "web"
# The React frontend that replaces it screen by screen (built from frontend/ by
# `npm run build`), served at /beta/ until it has every screen; absent until built.
WEB_BETA_DIR = Path(__file__).resolve().parent / "web_beta"
# Longest backtest window a request may ask for (about ten years of daily candles).
MAX_WINDOW_DAYS = 3660

# A running search writes its progress to the database at most this often.
SEARCH_PROGRESS_INTERVAL_S = 0.5

CandleLoader = Callable[..., pd.DataFrame]
_log = logging.getLogger(__name__)
Translator = Callable[[str], translator.Translation]
Suggester = Callable[..., tuple[suggester.Suggestion, ...]]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ParseRequest(_Body):
    text: str = Field(min_length=1, max_length=translator.MAX_TEXT_CHARS)


class DescribeRequest(_Body):
    strategy: dict[str, Any]


class BacktestRequest(_Body):
    strategy: dict[str, Any]
    input_text: str | None = Field(default=None, max_length=translator.MAX_TEXT_CHARS)


class SearchRequest(_Body):
    strategy: dict[str, Any]
    ranges: dict[str, Any]
    metric: str
    train_end: str | None = None
    walk_forward: dict[str, Any] | None = None


class SuggestRequest(_Body):
    strategy: dict[str, Any]
    language: str = "pl"


class SearchParametersRequest(_Body):
    strategy: dict[str, Any]
    walk_forward: dict[str, Any] | None = None


class ApiError(Exception):
    def __init__(self, status_code: int, errors: list[str], run_id: int | None = None):
        self.status_code = status_code
        self.errors = errors
        self.run_id = run_id  # set when the failed attempt was stored in the history


def create_app(
    *,
    store: RunStore | None = None,
    settings_path: Path = DEFAULT_SETTINGS_PATH,
    cache_dir: Path = data.DEFAULT_CACHE_DIR,
    load_candles: CandleLoader = data.load_candles,
    load_minute_candles: pipeline.MinuteLoader = data.load_minute_candles,
    translate: Translator = translator.translate,
    suggest: Suggester = suggester.suggest,
    background_searches: bool = True,
    search_workers: int | None = searching.SEARCH_WORKERS,
) -> FastAPI:
    """Build the app. The keyword arguments exist so tests can run without network or files.

    With ``background_searches`` False a search runs inside the request that starts it.
    ``search_workers`` None runs the combinations of a search in the server process instead
    of worker processes.
    """
    store = store if store is not None else RunStore(DEFAULT_DB_PATH)
    settings = _load_settings(settings_path)
    cache_locks = _CacheLocks()
    app = FastAPI(title="Backtest or Nothing", version=ENGINE_VERSION)
    # Searches left queued or running belong to a server that stopped: they never finish.
    store.interrupt_searches()

    @app.exception_handler(ApiError)
    def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        content: dict[str, Any] = {"errors": exc.errors}
        if exc.run_id is not None:
            content["run_id"] = exc.run_id
        return JSONResponse(status_code=exc.status_code, content=content)

    def run_and_store(
        strategy_json: dict[str, Any], input_text: str | None, *, approved: bool
    ) -> dict[str, Any]:
        """Validate, run and store one backtest; the response body of /api/backtest.

        A strategy that fails validation is not stored. One that passes but cannot be run
        (data, engine, Stage 4 feature) is stored with status "error" and raised as ApiError
        carrying its run id.
        """
        strategy = _validate(strategy_json)
        _check_window(strategy.start, strategy.end)

        def failed(status_code: int, message: str) -> ApiError:
            run_id = store.add(
                status="error",
                approved=approved,
                engine_version=ENGINE_VERSION,
                strategy=strategy_json,
                input_text=input_text,
                error=message,
            )
            return ApiError(status_code, [message], run_id=run_id)

        try:
            with cache_locks.get(strategy.asset, strategy.timeframe):
                candles = load_candles(
                    strategy.asset,
                    strategy.timeframe,
                    strategy.start,
                    strategy.end,
                    warmup_bars=WARMUP_BARS,
                    cache_dir=cache_dir,
                    allow_gaps=True,
                )
            backtest = pipeline.run_with_minutes(
                strategy, candles, load_minutes=load_minute_candles
            )
        except (data.BinanceError, httpx.HTTPError) as exc:
            raise failed(502, f"Binance is unavailable: {exc}") from None
        except (data.DataError, ValueError, NotImplementedError) as exc:
            raise failed(422, str(exc)) from None

        payload = result_payload(strategy, candles, backtest.result, backtest.stop_first)
        sha = pipeline.data_sha256(backtest, candles)
        run_id = store.add(
            status="ok",
            approved=approved,
            engine_version=ENGINE_VERSION,
            strategy=strategy_json,
            input_text=input_text,
            summary=payload["metrics"],
            result=payload,
            data_sha256=sha,
        )
        return {
            "run_id": run_id,
            "approved": approved,
            "engine_version": ENGINE_VERSION,
            "data_sha256": sha,
            **payload,
        }

    def run_search_job(search_id: int) -> None:
        """Run a queued search and store its result or its error."""
        spec = store.get_search(search_id).spec
        store.start_search(search_id)
        last_write = 0.0

        def progress(done: int, total: int) -> None:
            nonlocal last_write
            if done < total and time.monotonic() - last_write < SEARCH_PROGRESS_INTERVAL_S:
                return
            last_write = time.monotonic()
            store.search_progress(search_id, done)

        try:
            strategy, _, _ = searching.validate_spec(spec)
            with cache_locks.get(strategy.asset, strategy.timeframe):
                candles = load_candles(
                    strategy.asset,
                    strategy.timeframe,
                    strategy.start,
                    strategy.end,
                    warmup_bars=WARMUP_BARS,
                    cache_dir=cache_dir,
                    allow_gaps=True,
                )
            if spec.get("walk_forward") is not None:
                result = searching.run_walk_forward(
                    spec,
                    candles,
                    load_minutes=load_minute_candles,
                    progress=progress,
                    workers=search_workers,
                )
                summary = searching.walk_forward_summary_json(result)
                full = searching.walk_forward_json(result)
            else:
                result = searching.run_search(
                    spec,
                    candles,
                    load_minutes=load_minute_candles,
                    progress=progress,
                    workers=search_workers,
                )
                summary = searching.summary_json(result)
                full = searching.result_json(result)
        except (data.BinanceError, httpx.HTTPError) as exc:
            store.fail_search(search_id, f"Binance is unavailable: {exc}")
            return
        except (data.DataError, ValueError) as exc:
            store.fail_search(search_id, str(exc))
            return
        except Exception as exc:  # the runner thread must survive any bug in one search
            _log.exception("search %s failed", search_id)
            store.fail_search(search_id, f"unexpected error: {exc}")
            return
        store.finish_search(search_id, summary, full, result.data_sha256)

    runner = _SearchRunner(run_search_job) if background_searches else None
    app.state.search_runner = runner

    @app.exception_handler(RequestValidationError)
    def _bad_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"errors": errors})

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "engine_version": ENGINE_VERSION}

    @app.post("/api/parse")
    def parse(request: ParseRequest) -> dict[str, Any]:
        try:
            translation = translate(request.text)
        except translator.TranslationError as exc:
            raise ApiError(502, [str(exc)]) from None
        draft, filled = translator.fill_missing(translation.draft, settings)
        missing = translator.missing_fields(draft)
        response: dict[str, Any] = {
            "draft": draft,
            "filled": list(filled),
            "missing": list(missing),
            "assumptions": list(translation.assumptions),
            "unsupported": list(translation.unsupported),
            "errors": [],
            "description": None,
            "run": None,
        }
        if not missing:
            try:
                response["description"] = describe(parse_strategy(draft))
            except StrategyValidationError as exc:
                response["errors"] = exc.errors
        # A complete, valid translation is run at once and stored unapproved; the user then
        # approves it after reading the description. Text the format cannot express is not
        # run: the strategy would not be the one described.
        if response["description"] is not None and not translation.unsupported:
            try:
                body = run_and_store(draft, request.text, approved=False)
                response["run"] = {
                    "run_id": body["run_id"],
                    "status": "ok",
                    "metrics": body["metrics"],
                    "errors": [],
                }
            except ApiError as exc:
                response["run"] = {
                    "run_id": exc.run_id,
                    "status": "error",
                    "metrics": None,
                    "errors": exc.errors,
                }
        return response

    @app.post("/api/describe")
    def describe_strategy(request: DescribeRequest) -> dict[str, Any]:
        return {"description": describe(_validate(request.strategy))}

    @app.post("/api/backtest")
    def backtest(request: BacktestRequest) -> dict[str, Any]:
        # Started by the user after reading the description, so it is approved.
        return run_and_store(request.strategy, request.input_text, approved=True)

    @app.get("/api/runs")
    def list_runs(limit: int = 20, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= MAX_LIST_LIMIT or offset < 0:
            raise ApiError(
                422, [f"limit must be 1..{MAX_LIST_LIMIT} and offset must not be negative"]
            )
        return {
            "total": store.count(),
            "runs": [_summary_json(run) for run in store.list(limit=limit, offset=offset)],
        }

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: int) -> dict[str, Any]:
        run = store.get(run_id)
        if run is None:
            raise ApiError(404, [f"run {run_id} not found"])
        return _run_json(run)

    @app.post("/api/runs/{run_id}/approve")
    def approve_run(run_id: int) -> dict[str, Any]:
        """The user confirmed that the stored strategy is the one they meant."""
        try:
            found = store.approve(run_id)
        except StorageError as exc:
            raise ApiError(409, [str(exc)]) from None
        if not found:
            raise ApiError(404, [f"run {run_id} not found"])
        return {"run_id": run_id, "approved": True}

    @app.post("/api/searches/parameters")
    def search_parameters(request: SearchParametersRequest) -> dict[str, Any]:
        """The parameters a search of this strategy can vary, and the search limits.

        With ``walk_forward`` the limit is the one of that walk-forward, and ``rounds`` lists
        its windows.
        """
        strategy = _validate(request.strategy)
        parameters = searching.find_parameters(request.strategy)
        rounds = None
        if request.walk_forward is not None:
            spec = {"strategy": request.strategy, "ranges": {}, "metric": searching.METRICS[0],
                    "walk_forward": request.walk_forward}
            try:
                searching.validate_spec(spec)
            except searching.SearchSpecError as exc:
                raise ApiError(422, exc.errors) from None
            windows = searching.walk_forward_rounds(
                strategy.start, strategy.end,
                request.walk_forward["train_days"], request.walk_forward["test_days"],
            )
            rounds = [
                {"train": [str(d) for d in train], "test": [str(d) for d in test]}
                for train, test in windows
            ]
        return {
            "parameters": [
                {
                    "id": p.id,
                    "kind": p.kind,
                    "current": p.current,
                    "places": list(p.places),
                    "indicator": p.indicator,
                }
                for p in parameters
            ],
            "metrics": list(searching.METRICS),
            "max_combinations": searching.max_combinations(strategy, request.walk_forward),
            "rounds": rounds,
        }

    @app.post("/api/searches/suggest")
    def suggest_searches(request: SuggestRequest) -> dict[str, Any]:
        """Several search proposals from the language model: a paid request, made only when
        the user asks. The model never sees a result; the proposals only fill the form."""
        _validate(request.strategy)
        if request.language not in suggester.LANGUAGES:
            raise ApiError(
                422, [f"unsupported language {request.language!r}; allowed: "
                      f"{', '.join(suggester.LANGUAGES)}"]
            )
        if not searching.find_parameters(request.strategy):
            raise ApiError(422, ["the strategy has no parameters to vary"])
        try:
            suggestions = suggest(request.strategy, language=request.language)
        except suggester.SuggestionError as exc:
            raise ApiError(502, [str(exc)]) from None
        return {"suggestions": [suggester.suggestion_json(s) for s in suggestions]}

    @app.post("/api/searches", status_code=202)
    def start_search(request: SearchRequest) -> dict[str, Any]:
        """Validate and queue a search; poll GET /api/searches/{id} for progress."""
        spec = request.model_dump()
        try:
            strategy, _, values = searching.validate_spec(spec)
        except searching.SearchSpecError as exc:
            raise ApiError(422, exc.errors) from None
        _check_window(strategy.start, strategy.end)
        total = 1
        for options in values.values():
            total *= len(options)
        if request.walk_forward is not None:  # the whole grid in every round
            total *= len(
                searching.walk_forward_rounds(
                    strategy.start, strategy.end,
                    request.walk_forward["train_days"], request.walk_forward["test_days"],
                )
            )
        search_id = store.add_search(spec=spec, total=total, engine_version=ENGINE_VERSION)
        if runner is None:
            run_search_job(search_id)
        else:
            runner.submit(search_id)
        return {"search_id": search_id, "total": total}

    @app.get("/api/searches")
    def list_searches(limit: int = 20, offset: int = 0) -> dict[str, Any]:
        if not 1 <= limit <= MAX_LIST_LIMIT or offset < 0:
            raise ApiError(
                422, [f"limit must be 1..{MAX_LIST_LIMIT} and offset must not be negative"]
            )
        return {
            "total": store.count_searches(),
            "searches": [
                _search_summary_json(s) for s in store.list_searches(limit=limit, offset=offset)
            ],
        }

    @app.get("/api/searches/{search_id}")
    def get_search(search_id: int) -> dict[str, Any]:
        found = store.get_search(search_id)
        if found is None:
            raise ApiError(404, [f"search {search_id} not found"])
        return {
            **_search_summary_json(found),
            "data_sha256": found.data_sha256,
            "result": found.result,
        }

    if WEB_BETA_DIR.is_dir():

        @app.get("/beta", include_in_schema=False)
        def beta() -> RedirectResponse:
            return RedirectResponse("/beta/")

        app.mount(
            "/beta", _RevalidatedStaticFiles(directory=WEB_BETA_DIR, html=True), name="web_beta"
        )

    # Registered last: every path the API routes above do not match is a frontend file.
    app.mount("/", _RevalidatedStaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


class _RevalidatedStaticFiles(StaticFiles):
    """Static files the browser must revalidate on every load, so an update shows at once.

    An unchanged file still costs no download: the ETag check answers 304 Not Modified.
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def result_payload(
    strategy: Strategy,
    candles: pd.DataFrame,
    result: BacktestResult,
    stop_first: BacktestResult | None = None,
) -> dict[str, Any]:
    """Everything the result screen draws: metrics, trades, chart series and markers.

    ``stop_first`` is the same run with the stop assumed whenever one candle reached both
    levels (rule 19 without 1m candles); its return is reported for comparison.

    ``data_gaps`` lists the stretches Binance has no candles for (warmup included): the
    engine treats the candles around a gap as consecutive, so the result screen warns.
    """
    window = candles.loc[result.equity.index]
    step = data.TIMEFRAMES[strategy.timeframe]
    gaps = [
        {
            "after": _seconds(before),
            "before": _seconds(after),
            "missing_candles": int((after - before) / step) - 1,
        }
        for before, after in data.find_gaps(candles, strategy.timeframe)
    ]
    trades = [
        {
            "entry_time": _seconds(trade.entry_time),
            "entry_price": trade.entry_price,
            "exit_time": _seconds(trade.exit_time),
            "exit_price": trade.exit_price,
            "units": trade.units,
            "entry_cost": trade.entry_cost,
            "exit_cost": trade.exit_cost,
            "pnl": trade.pnl,
            "return_pct": trade.return_pct,
            "exit_reason": trade.exit_reason,
            "both_levels_hit": trade.both_levels_hit,
            "levels_resolution": trade.levels_resolution,
            "resolution_minute": (
                None if trade.resolution_minute is None else _seconds(trade.resolution_minute)
            ),
            "stop_price": trade.stop_price,
            "take_profit_price": trade.take_profit_price,
        }
        for trade in result.trades
    ]
    markers = []
    for trade in trades:
        markers.append({"time": trade["entry_time"], "side": "buy", "price": trade["entry_price"]})
        markers.append({"time": trade["exit_time"], "side": "sell", "price": trade["exit_price"]})
    return {
        "strategy": {
            "asset": strategy.asset,
            "timeframe": strategy.timeframe,
            "start": str(strategy.start),
            "end": str(strategy.end),
        },
        "data_gaps": gaps,
        "metrics": {
            "total_return_pct": result.total_return_pct,
            "buy_and_hold_pct": result.buy_and_hold_pct,
            "max_drawdown_pct": result.max_drawdown_pct,
            "num_trades": result.num_trades,
            "final_equity": result.final_equity,
            "stop_first_return_pct": (stop_first or result).total_return_pct,
        },
        "trades": trades,
        "markers": markers,
        "candles": [
            {"time": time, "open": o, "high": h, "low": low, "close": c}
            for time, o, h, low, c in zip(
                _seconds_index(window.index),
                window["open"].tolist(),
                window["high"].tolist(),
                window["low"].tolist(),
                window["close"].tolist(),
                strict=True,
            )
        ],
        "equity": _points(result.equity),
        "indicators": {label: _points(series) for label, series in result.indicators.items()},
    }


class _SearchRunner:
    """Runs queued searches one at a time on a background thread, started on first use."""

    def __init__(self, run: Callable[[int], None]) -> None:
        self._run = run
        self._queue: queue.Queue[int] = queue.Queue()
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None

    def submit(self, search_id: int) -> None:
        with self._guard:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="search", daemon=True)
                self._thread.start()
        self._queue.put(search_id)

    def join(self) -> None:
        """Wait until every submitted search has finished (for tests)."""
        self._queue.join()

    def _work(self) -> None:
        while True:
            search_id = self._queue.get()
            try:
                self._run(search_id)
            except Exception:
                _log.exception("search %s could not be stored", search_id)
            finally:
                self._queue.task_done()


class _CacheLocks:
    """One lock per Parquet cache file, so two requests never write the same file at once.

    This protects the threads of one server process; several worker processes would need a
    file lock instead.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[tuple[str, str], threading.Lock] = {}

    def get(self, symbol: str, timeframe: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault((symbol, timeframe), threading.Lock())


def _load_settings(path: Path) -> dict[str, Any]:
    try:
        settings = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"cannot load the settings file {path}: {exc}") from None
    try:
        translator.fill_missing({}, settings)  # rejects rules and unknown fields at startup
    except translator.TranslationError as exc:
        raise RuntimeError(f"{path}: {exc}") from None
    return settings


def _validate(strategy_json: dict[str, Any]) -> Strategy:
    try:
        return parse_strategy(strategy_json)
    except StrategyValidationError as exc:
        raise ApiError(422, exc.errors) from None


def _check_window(start: date, end: date) -> None:
    days = (end - start).days + 1
    if days > MAX_WINDOW_DAYS:
        raise ApiError(
            422, [f"the window has {days} days; the limit is {MAX_WINDOW_DAYS} days"]
        )


def _summary_json(run: RunSummary) -> dict[str, Any]:
    return {
        "id": run.id,
        "created_at": run.created_at.isoformat(),
        "status": run.status,
        "approved": run.approved,
        "engine_version": run.engine_version,
        "input_text": run.input_text,
        "strategy": run.strategy,
        "summary": run.summary,
        "error": run.error,
    }


def _search_summary_json(search: SearchSummary | Search) -> dict[str, Any]:
    return {
        "id": search.id,
        "created_at": search.created_at.isoformat(),
        "status": search.status,
        "engine_version": search.engine_version,
        "spec": search.spec,
        "done": search.done,
        "total": search.total,
        "summary": search.summary,
        "error": search.error,
    }


def _run_json(run: Run) -> dict[str, Any]:
    return {**_summary_json(run), "data_sha256": run.data_sha256, "result": run.result}


def _seconds(ts: pd.Timestamp) -> int:
    return int(ts.timestamp())


def _seconds_index(index: pd.DatetimeIndex) -> list[int]:
    return index.as_unit("s").asi8.tolist()


def _points(series: pd.Series) -> list[dict[str, Any]]:
    return [
        {"time": time, "value": value}
        for time, value in zip(_seconds_index(series.index), series.tolist(), strict=True)
    ]
