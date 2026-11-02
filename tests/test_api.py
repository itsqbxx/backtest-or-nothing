"""Offline tests for the HTTP API: synthetic candles, a fake translator, a temporary database."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backtester import api
from backtester import search as searching
from backtester.data import BinanceError, DataError
from backtester.engine import ENGINE_VERSION
from backtester.schema import parse_strategy
from backtester.storage import RunStore
from backtester.suggest import Suggestion, SuggestionError
from backtester.translate import Translation, TranslationError, missing_fields

REPO_ROOT = Path(__file__).resolve().parents[1]
SETTINGS = REPO_ROOT / "examples" / "settings" / "base.json"
START = pd.Timestamp("2024-01-01", tz="UTC")
WINDOW_CLOSES = [50, 110, 120, 80, 85]


def cond(left: dict, op: str, right: dict) -> dict:
    return {"left": left, "op": op, "right": right}


CLOSE = {"ind": "close"}
STRATEGY = {
    "schema_version": 1,
    "asset": "TESTUSDT",
    "timeframe": "1d",
    "start": "2024-01-01",
    "end": "2024-01-05",
    "direction": "long",
    "entry": [cond(CLOSE, "above", {"value": 100})],
    "exit": [cond(CLOSE, "below", {"value": 90})],
    "sizing": {"type": "equity_pct", "value": 100},
    "stop_loss_pct": None,
    "take_profit_pct": None,
    "costs": {"fee_pct": 0, "slippage_pct": 0},
    "initial_capital": 100000,
}


def seconds(day: int) -> int:
    return int((START + pd.Timedelta(days=day)).timestamp())


def fake_candles(symbol, timeframe, start, end, warmup_bars=0, *, cache_dir=None,
                 allow_gaps=False):
    closes = [50.0] * warmup_bars + [float(c) for c in WINDOW_CLOSES]
    index = pd.date_range(START - pd.Timedelta(days=warmup_bars), periods=len(closes), freq="D")
    return pd.DataFrame(
        {"open": closes, "high": closes, "low": closes, "close": closes, "volume": 1.0},
        index=pd.DatetimeIndex(index, name="open_time"),
    )


def failing_loader(exc: Exception):
    def load(*args, **kwargs):
        raise exc

    return load


SOL_DRAFT = {
    "schema_version": 1,
    "asset": "SOLUSDT",
    "direction": "long",
    "entry": [cond({"ind": "sma", "period": 15}, "above", {"ind": "sma", "period": 30})],
    "exit": [cond({"ind": "sma", "period": 15}, "below", {"ind": "sma", "period": 30})],
}


def fake_translate(draft=SOL_DRAFT, unsupported=(), error=None):
    def translate(text):
        if error is not None:
            raise TranslationError(error)
        return Translation(draft, missing_fields(draft), ("SOL jako SOLUSDT.",), unsupported)

    return translate


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "runs.sqlite3")


def no_minute_candles(symbol, timeframe, open_times):
    raise AssertionError(f"unexpected 1m candle request for {open_times}")


def test_the_react_frontend_is_served_at_beta_once_built(store, tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    monkeypatch.setattr(api, "WEB_BETA_DIR", tmp_path)
    http = client(store)

    page = http.get("/beta/")
    assert page.status_code == 200
    assert page.text == "<div id=root></div>"
    assert page.headers["cache-control"] == "no-cache"
    redirect = http.get("/beta", follow_redirects=False)
    assert (redirect.status_code, redirect.headers["location"]) == (307, "/beta/")
    assert "<title>Backtest or Nothing</title>" in http.get("/").text  # the old one stays at /


def test_without_a_build_there_is_no_beta(store, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "WEB_BETA_DIR", tmp_path / "not-built")
    assert client(store).get("/beta/").status_code == 404


def no_suggest(strategy, *, language):
    raise AssertionError("no search suggestions expected")


def client(store, **overrides) -> TestClient:
    options = dict(store=store, settings_path=SETTINGS, load_candles=fake_candles,
                   load_minute_candles=no_minute_candles, translate=fake_translate(),
                   search_workers=None, suggest=no_suggest)
    options.update(overrides)
    return TestClient(api.create_app(**options))


def test_health(store):
    assert client(store).get("/api/health").json() == {
        "status": "ok", "engine_version": ENGINE_VERSION
    }


def test_describe(store):
    response = client(store).post("/api/describe", json={"strategy": STRATEGY})
    assert response.status_code == 200
    assert "Wejście: gdy zacznie być spełnione: cena zamknięcia powyżej 100." in (
        response.json()["description"]
    )


def test_describe_invalid_strategy_lists_errors(store):
    bad = {**STRATEGY, "entry": [cond({"ind": "wma", "period": 3}, "above", CLOSE)]}
    response = client(store).post("/api/describe", json={"strategy": bad})
    assert response.status_code == 422
    assert response.json() == {
        "errors": ["entry[0].left.ind: unknown indicator 'wma'; allowed: close, sma, ema, rsi"]
    }


def test_backtest_returns_result_and_stores_the_run(store):
    http = client(store)
    response = http.post("/api/backtest", json={"strategy": STRATEGY, "input_text": "tekst"})

    assert response.status_code == 200
    body = response.json()
    assert body["engine_version"] == ENGINE_VERSION
    assert len(body["data_sha256"]) == 64
    assert body["metrics"]["num_trades"] == 1
    assert body["metrics"]["total_return_pct"] == pytest.approx((80 / 110 - 1) * 100)
    assert body["trades"][0]["entry_time"] == seconds(1)
    assert body["trades"][0]["exit_reason"] == "exit_signal"
    assert body["markers"] == [
        {"time": seconds(1), "side": "buy", "price": 110.0},
        {"time": seconds(3), "side": "sell", "price": 80.0},
    ]
    assert [candle["time"] for candle in body["candles"]] == [seconds(i) for i in range(5)]
    assert [candle["close"] for candle in body["candles"]] == WINDOW_CLOSES
    assert [point["time"] for point in body["equity"]] == [seconds(i) for i in range(5)]
    assert body["indicators"] == {}

    run = http.get(f"/api/runs/{body['run_id']}").json()
    assert run["status"] == "ok"
    assert run["input_text"] == "tekst"
    assert run["strategy"] == STRATEGY
    assert run["data_sha256"] == body["data_sha256"]
    stored = {key: value for key, value in body.items()
              if key not in ("run_id", "approved", "engine_version", "data_sha256")}
    assert run["result"] == stored


def test_backtest_returns_indicator_series(store):
    strategy = {**STRATEGY, "entry": [cond(CLOSE, "above", {"ind": "sma", "period": 3})]}
    body = client(store).post("/api/backtest", json={"strategy": strategy}).json()
    sma = body["indicators"]["sma(3)"]
    assert [point["time"] for point in sma] == [seconds(i) for i in range(5)]
    assert [point["value"] for point in sma] == pytest.approx([50, 70, 280 / 3, 310 / 3, 95])


def test_invalid_strategy_is_not_run_or_stored(store):
    bad = {**STRATEGY, "start": "2024-02-01"}
    response = client(store).post("/api/backtest", json={"strategy": bad})
    assert response.status_code == 422
    assert "must be before end" in response.json()["errors"][0]
    assert store.count() == 0


def test_window_longer_than_the_limit_is_refused(store):
    long = {**STRATEGY, "start": "2010-01-01", "end": "2024-01-05"}
    response = client(store).post("/api/backtest", json={"strategy": long})
    assert response.status_code == 422
    assert f"the limit is {api.MAX_WINDOW_DAYS} days" in response.json()["errors"][0]
    assert store.count() == 0


@pytest.mark.parametrize(
    ("loader", "status", "message"),
    [
        (failing_loader(BinanceError("HTTP 451")), 502, "Binance is unavailable"),
        (failing_loader(httpx.ConnectError("no route")), 502, "Binance is unavailable"),
        (failing_loader(DataError("candle is not closed yet")), 422, "not closed yet"),
    ],
)
def test_data_errors_are_mapped_and_stored(store, loader, status, message):
    response = client(store, load_candles=loader).post("/api/backtest", json={"strategy": STRATEGY})
    assert response.status_code == status
    assert message in response.json()["errors"][0]
    (run,) = store.list()
    assert run.status == "error"
    assert message in run.error


def test_gaps_in_the_data_are_reported_with_the_result(store):
    def loader_with_gap(*args, **kwargs):
        assert kwargs["allow_gaps"] is True
        return fake_candles(*args, **kwargs).drop(START + pd.Timedelta(days=2))

    http = client(store, load_candles=loader_with_gap)
    response = http.post("/api/backtest", json={"strategy": STRATEGY})
    assert response.status_code == 200
    gaps = response.json()["data_gaps"]
    assert gaps == [{"after": seconds(1), "before": seconds(3), "missing_candles": 1}]
    assert store.get(response.json()["run_id"]).result["data_gaps"] == gaps


def test_complete_data_has_no_gaps(store):
    response = client(store).post("/api/backtest", json={"strategy": STRATEGY})
    assert response.json()["data_gaps"] == []


def test_both_levels_in_one_candle_are_decided_on_1m_candles(store):
    # Entry at 110 on day 1; day 2 reaches both the stop (104.5) and the take profit (121).
    def loader(*args, **kwargs):
        candles = fake_candles(*args, **kwargs)
        candles.loc[START + pd.Timedelta(days=2), ["open", "high", "low"]] = [110, 125, 100]
        return candles

    requested = []

    def minute_loader(symbol, timeframe, open_times):
        requested.append((symbol, timeframe, list(open_times)))
        start = START + pd.Timedelta(days=2)
        index = pd.DatetimeIndex([start, start + pd.Timedelta(minutes=1)], name="open_time")
        return {start: pd.DataFrame(
            {"open": [110.0, 112.0], "high": [112.0, 122.0], "low": [109.0, 111.0],
             "close": [112.0, 120.0], "volume": 1.0}, index=index)}

    strategy = {**STRATEGY, "stop_loss_pct": 5, "take_profit_pct": 10}
    http = client(store, load_candles=loader, load_minute_candles=minute_loader)
    body = http.post("/api/backtest", json={"strategy": strategy}).json()

    assert requested == [("TESTUSDT", "1d", [START + pd.Timedelta(days=2)])]
    (trade,) = body["trades"]
    assert (trade["exit_reason"], trade["exit_price"]) == ("take_profit", pytest.approx(121))
    assert trade["both_levels_hit"] is True
    assert trade["levels_resolution"] == "1m"
    assert trade["resolution_minute"] == seconds(2) + 60
    assert body["metrics"]["total_return_pct"] == pytest.approx(10)
    assert body["metrics"]["stop_first_return_pct"] == pytest.approx(-5)
    assert store.get(body["run_id"]).summary["stop_first_return_pct"] == pytest.approx(-5)


def test_without_both_levels_no_1m_candles_are_requested(store):
    body = client(store).post("/api/backtest", json={"strategy": STRATEGY}).json()
    assert body["metrics"]["stop_first_return_pct"] == body["metrics"]["total_return_pct"]
    assert all(trade["levels_resolution"] is None for trade in body["trades"])


def test_position_above_the_equity_is_refused(store):
    strategy = {**STRATEGY, "stop_loss_pct": 1, "sizing": {"type": "risk_pct", "value": 2}}
    response = client(store).post("/api/backtest", json={"strategy": strategy})
    assert response.status_code == 422
    assert "needs leverage" in response.json()["errors"][0]
    assert store.count() == 0  # invalid strategies are not stored


def test_runs_are_listed_newest_first(store):
    http = client(store)
    first = http.post("/api/backtest", json={"strategy": STRATEGY}).json()["run_id"]
    second = http.post("/api/backtest", json={"strategy": STRATEGY}).json()["run_id"]

    body = http.get("/api/runs", params={"limit": 1}).json()
    assert body["total"] == 2
    assert [run["id"] for run in body["runs"]] == [second]
    assert body["runs"][0]["summary"]["num_trades"] == 1
    assert "result" not in body["runs"][0]
    assert [r["id"] for r in http.get("/api/runs", params={"offset": 1}).json()["runs"]] == [first]


def test_runs_paging_and_unknown_run(store):
    http = client(store)
    assert http.get("/api/runs", params={"limit": 0}).status_code == 422
    assert http.get("/api/runs", params={"offset": -1}).status_code == 422
    response = http.get("/api/runs/99")
    assert response.status_code == 404
    assert response.json() == {"errors": ["run 99 not found"]}


def test_parse_fills_settings_and_reads_back(store):
    body = client(store).post("/api/parse", json={"text": "Kupuj SOL..."}).json()
    assert body["missing"] == []
    assert body["filled"] == [
        "timeframe", "start", "end", "sizing", "stop_loss_pct", "take_profit_pct", "costs",
        "initial_capital",
    ]
    assert body["assumptions"] == ["SOL jako SOLUSDT."]
    assert body["errors"] == []
    assert body["draft"]["costs"] == {"fee_pct": 0.05, "slippage_pct": 0.02}
    assert "Wejście: gdy zacznie być spełnione: SMA(15) powyżej SMA(30)." in body["description"]


def test_parse_reports_what_is_still_missing(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"timeframe": "1d"}), encoding="utf-8")
    body = client(store, settings_path=settings).post("/api/parse", json={"text": "x"}).json()
    assert body["filled"] == ["timeframe"]
    assert "costs" in body["missing"]
    assert body["description"] is None


def test_parse_passes_unsupported_parts_through(store):
    http = client(store, translate=fake_translate(unsupported=("MACD",)))
    body = http.post("/api/parse", json={"text": "x"}).json()
    assert body["unsupported"] == ["MACD"]
    assert body["run"] is None  # the strategy would not be the one described
    assert store.count() == 0


@pytest.fixture
def window_settings(tmp_path):
    """The server settings with the synthetic candles' window (STRATEGY's dates)."""
    settings = {key: STRATEGY[key] for key in (
        "timeframe", "start", "end", "sizing", "stop_loss_pct", "take_profit_pct", "costs",
        "initial_capital",
    )}
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    return path


def test_complete_translation_is_run_and_stored_unapproved(store, window_settings):
    http = client(store, settings_path=window_settings)
    body = http.post("/api/parse", json={"text": "Kupuj SOL..."}).json()

    run = body["run"]
    assert (run["status"], run["errors"]) == ("ok", [])
    stored = http.get(f"/api/runs/{run['run_id']}").json()
    assert stored["summary"] == run["metrics"]
    assert stored["approved"] is False
    assert stored["input_text"] == "Kupuj SOL..."
    assert stored["strategy"] == body["draft"]
    assert http.get("/api/runs").json()["runs"][0]["approved"] is False


def test_approving_a_translated_run(store, window_settings):
    http = client(store, settings_path=window_settings)
    run_id = http.post("/api/parse", json={"text": "x"}).json()["run"]["run_id"]

    response = http.post(f"/api/runs/{run_id}/approve")
    assert response.json() == {"run_id": run_id, "approved": True}
    assert http.get(f"/api/runs/{run_id}").json()["approved"] is True
    assert store.count() == 1  # approving does not run it again


def test_backtest_started_by_the_user_is_approved(store):
    body = client(store).post("/api/backtest", json={"strategy": STRATEGY}).json()
    assert body["approved"] is True
    assert store.get(body["run_id"]).approved is True


def test_translated_run_that_fails_is_stored_unapproved(store, window_settings):
    loader = failing_loader(DataError("candle is not closed yet"))
    http = client(store, settings_path=window_settings, load_candles=loader)
    body = http.post("/api/parse", json={"text": "x"}).json()

    assert body["description"] is not None  # the translation is still shown
    run = body["run"]
    assert (run["status"], run["metrics"]) == ("error", None)
    assert "not closed yet" in run["errors"][0]
    stored = store.get(run["run_id"])
    assert (stored.status, stored.approved) == ("error", False)
    response = http.post(f"/api/runs/{run['run_id']}/approve")
    assert response.status_code == 409
    assert "cannot be approved" in response.json()["errors"][0]


def test_translation_with_missing_fields_is_not_run(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"timeframe": "1d"}), encoding="utf-8")
    body = client(store, settings_path=settings).post("/api/parse", json={"text": "x"}).json()
    assert body["run"] is None
    assert store.count() == 0


def test_approving_an_unknown_run(store):
    response = client(store).post("/api/runs/99/approve")
    assert response.status_code == 404
    assert response.json() == {"errors": ["run 99 not found"]}


def test_failed_backtest_returns_its_run_id(store):
    http = client(store, load_candles=failing_loader(DataError("candle is not closed yet")))
    body = http.post("/api/backtest", json={"strategy": STRATEGY}).json()
    assert store.get(body["run_id"]).status == "error"


def test_parse_translation_error_is_502(store):
    http = client(store, translate=fake_translate(error="DeepSeek API error: HTTP 401"))
    response = http.post("/api/parse", json={"text": "x"})
    assert response.status_code == 502
    assert response.json() == {"errors": ["DeepSeek API error: HTTP 401"]}


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "x" * 2001}, {}, {"text": "x", "y": 1}])
def test_parse_rejects_bad_requests(store, body):
    response = client(store).post("/api/parse", json=body)
    assert response.status_code == 422
    assert response.json()["errors"]


def test_bad_settings_file_stops_the_app(store, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text('{"entry": []}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="cannot contain 'entry'"):
        api.create_app(store=store, settings_path=settings)


def test_cache_locks_are_per_file():
    locks = api._CacheLocks()
    assert locks.get("SOLUSDT", "1d") is locks.get("SOLUSDT", "1d")
    assert locks.get("SOLUSDT", "1d") is not locks.get("BTCUSDT", "1d")


def test_frontend_is_served_at_the_root(store):
    http = client(store)
    page = http.get("/")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert '<html lang="pl">' in page.text
    for path in ("/app.js", "/style.css", "/vendor/lightweight-charts.standalone.production.js"):
        assert http.get(path).status_code == 200, path


def test_api_routes_win_over_frontend_files(store):
    http = client(store)
    assert http.get("/api/health").json()["status"] == "ok"
    assert http.get("/api/runs/99").json() == {"errors": ["run 99 not found"]}
    assert http.get("/missing.js").status_code == 404


def test_pinned_chart_library_version():
    library = api.WEB_DIR / "vendor" / "lightweight-charts.standalone.production.js"
    assert "Lightweight Charts" in library.read_text(encoding="utf-8")[:200]
    assert "v5.2.1" in library.read_text(encoding="utf-8")[:200]
    assert (api.WEB_DIR / "vendor" / "lightweight-charts-LICENSE.txt").exists()


def test_frontend_files_are_revalidated_on_every_load(store):
    http = client(store)
    first = http.get("/app.js")
    assert first.headers["cache-control"] == "no-cache"
    again = http.get("/app.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


SEARCH = {
    "strategy": STRATEGY,
    "ranges": {"value 100 vs close": {"from": 100, "to": 115, "step": 15}},
    "metric": "total_return_pct",
}


def test_search_parameters_of_a_strategy(store):
    response = client(store).post("/api/searches/parameters", json={"strategy": STRATEGY})
    body = response.json()
    assert [(p["id"], p["kind"], p["current"]) for p in body["parameters"]] == [
        ("value 100 vs close", "value", 100),
        ("value 90 vs close", "value", 90),
    ]
    assert body["metrics"] == ["total_return_pct", "return_over_drawdown"]
    assert body["max_combinations"] == 100_000  # 5 daily candles: the fixed cap
    assert body["rounds"] is None


def test_search_suggestions_come_from_the_model_and_are_checked(store):
    asked = []

    def fake_suggest(strategy, *, language):
        asked.append((strategy, language))
        return (
            Suggestion(
                "Szeroko",
                "Duży zakres progu.",
                {"ranges": {"value 100 vs close": {"from": 90, "to": 120, "step": 10}},
                 "metric": "total_return_pct"},
                {"value 100 vs close": "próg wejścia"},
                (),
            ),
        )

    http = client(store, suggest=fake_suggest)
    response = http.post("/api/searches/suggest", json={"strategy": STRATEGY, "language": "en"})
    assert response.status_code == 200
    assert response.json() == {"suggestions": [{
        "name": "Szeroko",
        "reason": "Duży zakres progu.",
        "spec": {"ranges": {"value 100 vs close": {"from": 90, "to": 120, "step": 10}},
                 "metric": "total_return_pct"},
        "reasons": {"value 100 vs close": "próg wejścia"},
        "errors": [],
    }]}
    assert asked == [(STRATEGY, "en")]
    assert store.count_searches() == 0  # a proposal never runs by itself


def test_search_suggestion_errors(store):
    def failing(strategy, *, language):
        raise SuggestionError("DeepSeek API error: HTTP 500: busy")

    http = client(store, suggest=failing)
    response = http.post("/api/searches/suggest", json={"strategy": STRATEGY})
    assert response.status_code == 502
    assert response.json()["errors"] == ["DeepSeek API error: HTTP 500: busy"]
    bad = http.post("/api/searches/suggest", json={"strategy": STRATEGY, "language": "de"})
    assert bad.status_code == 422
    invalid = http.post("/api/searches/suggest", json={"strategy": {**STRATEGY, "timeframe": "1w"}})
    assert invalid.status_code == 422


def test_search_parameters_of_a_walk_forward(store):
    http = client(store)
    walk_forward = {"train_days": 2, "test_days": 2}
    body = http.post(
        "/api/searches/parameters", json={"strategy": STRATEGY, "walk_forward": walk_forward}
    ).json()
    # 5 days: train 1-2 January, test 3-4 January and the day left over.
    assert body["rounds"] == [
        {"train": ["2024-01-01", "2024-01-02"], "test": ["2024-01-03", "2024-01-05"]}
    ]
    assert body["max_combinations"] == searching.max_combinations(
        parse_strategy(STRATEGY), walk_forward
    )
    bad = http.post(
        "/api/searches/parameters",
        json={"strategy": STRATEGY, "walk_forward": {"train_days": 5, "test_days": 2}},
    )
    assert bad.status_code == 422
    assert "leaves no test part" in bad.json()["errors"][0]


def test_walk_forward_search_runs_and_stores_its_rounds(store):
    http = client(store, background_searches=False)
    spec = {**SEARCH, "walk_forward": {"train_days": 2, "test_days": 2}}
    response = http.post("/api/searches", json=spec)
    assert response.status_code == 202
    assert response.json()["total"] == 2  # 2 combinations x 1 round

    search = http.get(f"/api/searches/{response.json()['search_id']}").json()
    assert search["status"] == "done"
    result = search["result"]
    assert [r["test"] for r in result["rounds"]] == [["2024-01-03", "2024-01-05"]]
    assert result["walk_forward"] == {"train_days": 2, "test_days": 2}
    assert result["equity"][0]["time"] == 1704240000  # 2024-01-03
    assert search["summary"]["rounds"] == 1
    assert search["summary"]["metrics"] == result["metrics"]


def test_search_runs_and_stores_every_combination(store):
    http = client(store, background_searches=False)
    response = http.post("/api/searches", json=SEARCH)
    assert response.status_code == 202
    assert response.json()["total"] == 2

    search = http.get(f"/api/searches/{response.json()['search_id']}").json()
    assert (search["status"], search["done"], search["total"]) == ("done", 2, 2)
    assert search["engine_version"] == ENGINE_VERSION
    assert search["spec"]["ranges"] == SEARCH["ranges"]
    result = search["result"]
    assert [c["params"] for c in result["combinations"]] == [
        {"value 100 vs close": 100, "value 90 vs close": 90},
        {"value 100 vs close": 115, "value 90 vs close": 90},
    ]
    assert result["varied"] == ["value 100 vs close"]
    assert search["summary"]["best"]["params"] == result["combinations"][result["best"]]["params"]

    listed = http.get("/api/searches").json()
    assert listed["total"] == 1
    assert listed["searches"][0]["summary"] == search["summary"]
    assert "result" not in listed["searches"][0]


def test_invalid_search_is_refused_and_not_stored(store):
    bad = {**SEARCH, "ranges": {"sma(9)": {"from": 1, "to": 2, "step": 1}}}
    response = client(store, background_searches=False).post("/api/searches", json=bad)
    assert response.status_code == 422
    assert "unknown parameter 'sma(9)'" in response.json()["errors"][0]
    assert store.count_searches() == 0


def test_search_data_error_is_stored(store):
    http = client(store, background_searches=False,
                  load_candles=failing_loader(BinanceError("HTTP 451")))
    search_id = http.post("/api/searches", json=SEARCH).json()["search_id"]
    search = http.get(f"/api/searches/{search_id}").json()
    assert search["status"] == "error"
    assert "Binance is unavailable" in search["error"]


def test_search_runs_in_the_background(store):
    app = api.create_app(store=store, settings_path=SETTINGS, load_candles=fake_candles,
                         load_minute_candles=no_minute_candles, translate=fake_translate())
    http = TestClient(app)
    search_id = http.post("/api/searches", json=SEARCH).json()["search_id"]
    app.state.search_runner.join()
    assert http.get(f"/api/searches/{search_id}").json()["status"] == "done"


def test_unknown_search_is_404(store):
    assert client(store).get("/api/searches/7").status_code == 404


def test_unfinished_searches_are_interrupted_when_the_server_starts(store):
    search_id = store.add_search(spec=SEARCH, total=2, engine_version=ENGINE_VERSION)
    search = client(store).get(f"/api/searches/{search_id}").json()
    assert search["status"] == "interrupted"
