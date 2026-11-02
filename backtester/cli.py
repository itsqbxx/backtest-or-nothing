"""Command line interface: ``python -m backtester run|search|describe|translate|serve ...``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
import uvicorn

from backtester.data import (
    DEFAULT_CACHE_DIR,
    DataError,
    find_gaps,
    load_candles,
    load_minute_candles,
)
from backtester.describe import describe
from backtester.engine import WARMUP_BARS, BacktestResult
from backtester.pipeline import run_with_minutes
from backtester.schema import Strategy, StrategyValidationError, parse_strategy
from backtester.search import (
    SEARCH_WORKERS,
    SearchResult,
    SearchSpecError,
    WalkForwardResult,
    run_search,
    run_walk_forward,
    validate_spec,
)
from backtester.translate import TranslationError, fill_missing, missing_fields, translate

# The API listens on this computer only by default; until HTTPS and a password exist
# (Stage 3C) it must not be reachable from other machines.
SERVE_HOST = "127.0.0.1"
SERVE_PORT = 8000


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backtester",
        description="Backtest trading strategies described as strict JSON on Binance candles.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="backtest a strategy JSON file")
    run.add_argument("strategy", type=Path, help="path to the strategy JSON file")
    run.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Parquet candle cache directory (default: {DEFAULT_CACHE_DIR})",
    )
    search_cmd = commands.add_parser("search", help="run a parameter search JSON file")
    search_cmd.add_argument("spec", type=Path, help="path to the search JSON file")
    search_cmd.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f"Parquet candle cache directory (default: {DEFAULT_CACHE_DIR})",
    )
    describe_cmd = commands.add_parser("describe", help="print a strategy in Polish")
    describe_cmd.add_argument("strategy", type=Path, help="path to the strategy JSON file")
    translate_cmd = commands.add_parser(
        "translate", help="turn a strategy text into strategy JSON (DeepSeek API)"
    )
    translate_cmd.add_argument("text", help="the strategy described in words, in quotes")
    translate_cmd.add_argument(
        "--base",
        type=Path,
        help="JSON file with settings (costs, capital, dates, ...) for fields the text omits",
    )
    translate_cmd.add_argument(
        "-o", "--output", type=Path, help="write the strategy JSON to this file"
    )
    serve_cmd = commands.add_parser("serve", help="start the HTTP API (FastAPI + uvicorn)")
    serve_cmd.add_argument(
        "--host",
        default=SERVE_HOST,
        help=f"address to listen on (default: {SERVE_HOST}, this computer only)",
    )
    serve_cmd.add_argument(
        "--port", type=int, default=SERVE_PORT, help=f"port (default: {SERVE_PORT})"
    )
    args = parser.parse_args(argv)
    if args.command == "serve":
        return _serve(args.host, args.port)
    if args.command == "describe":
        return _describe(args.strategy)
    if args.command == "translate":
        return _translate(args.text, args.base, args.output)
    if args.command == "search":
        return _search(args.spec, args.cache_dir)
    return _run(args.strategy, args.cache_dir)


def _read_strategy(path: Path) -> Strategy | None:
    """Read and validate a strategy file; print the problem and return None on failure."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return None
    try:
        return parse_strategy(text)
    except StrategyValidationError as exc:
        print(f"error: {path}: {exc}", file=sys.stderr)
        return None


def _describe(path: Path) -> int:
    strategy = _read_strategy(path)
    if strategy is None:
        return 2
    print(describe(strategy))
    return 0


def _serve(host: str, port: int) -> int:
    uvicorn.run("backtester.api:create_app", factory=True, host=host, port=port)
    return 0


def _translate(text: str, base_path: Path | None, output: Path | None) -> int:
    base: dict = {}
    if base_path is not None:
        try:
            base = json.loads(base_path.read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"error: cannot read {base_path}: {exc}", file=sys.stderr)
            return 2
        except ValueError as exc:
            print(f"error: {base_path}: invalid JSON: {exc}", file=sys.stderr)
            return 2
    try:
        translation = translate(text)
    except TranslationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for assumption in translation.assumptions:
        print(f"assumption: {assumption}")
    if translation.unsupported:
        print(
            "error: the strategy format cannot express these parts of the text:\n"
            + "\n".join(f"  - {part}" for part in translation.unsupported),
            file=sys.stderr,
        )
        return 2
    try:
        draft, filled = fill_missing(translation.draft, base)
    except TranslationError as exc:
        print(f"error: {base_path}: {exc}", file=sys.stderr)
        return 2
    if filled:
        print(f"from {base_path}: {', '.join(filled)}")
    missing = missing_fields(draft)
    if missing:
        print(
            f"error: the text does not state: {', '.join(missing)}\n"
            "add them to the text, or put the settings in a file given with --base",
            file=sys.stderr,
        )
        return 2
    try:
        strategy = parse_strategy(draft)
    except StrategyValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # Schema field order, so the file reads like the examples.
    strategy_json = json.dumps(
        {name: draft[name] for name in Strategy.model_fields}, indent=2, ensure_ascii=False
    )
    print()
    print(describe(strategy))
    print()
    if output is None:
        print(strategy_json)
        return 0
    try:
        output.write_text(strategy_json + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"error: cannot write {output}: {exc}", file=sys.stderr)
        return 1
    print(f"saved to {output}")
    return 0


def _run(path: Path, cache_dir: Path) -> int:
    strategy = _read_strategy(path)
    if strategy is None:
        return 2
    try:
        candles = load_candles(
            strategy.asset,
            strategy.timeframe,
            strategy.start,
            strategy.end,
            warmup_bars=WARMUP_BARS,
            cache_dir=cache_dir,
            allow_gaps=True,
        )
        backtest = run_with_minutes(strategy, candles)
    except (DataError, httpx.HTTPError, ValueError, NotImplementedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(format_report(strategy, backtest.result))
    if backtest.minute_candles:
        print(
            f"\n{len(backtest.minute_candles)} candle(s) reached both levels and were decided "
            f"on 1m candles; with the stop assumed the return would be "
            f"{backtest.stop_first.total_return_pct:+.2f} %"
        )
    for before, after in find_gaps(candles, strategy.timeframe):
        print(f"warning: Binance has no candles between {before} and {after}", file=sys.stderr)
    return 0


def _search(path: Path, cache_dir: Path) -> int:
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"error: {path}: invalid JSON: {exc}", file=sys.stderr)
        return 2
    try:
        strategy, _, _ = validate_spec(spec)
    except SearchSpecError as exc:
        print(f"error: {path}: {exc}", file=sys.stderr)
        return 2

    def progress(done: int, total: int) -> None:
        if done == total or done % max(total // 10, 1) == 0:
            print(f"{done}/{total}", file=sys.stderr)

    try:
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
            walk_forward = run_walk_forward(
                spec,
                candles,
                load_minutes=load_minute_candles,
                progress=progress,
                workers=SEARCH_WORKERS,
            )
        else:
            result = run_search(
                spec,
                candles,
                load_minutes=load_minute_candles,
                progress=progress,
                workers=SEARCH_WORKERS,
            )
    except (DataError, httpx.HTTPError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if spec.get("walk_forward") is not None:
        print(format_walk_forward(walk_forward))
    else:
        print(format_search(result))
    return 0


def format_walk_forward(result: WalkForwardResult) -> str:
    """Every round with its chosen combination, then the joined test parts."""
    ids = result.varied or tuple(p.id for p in result.parameters)
    lines = [
        f"walk-forward: {len(result.rounds)} rounds of {result.train_days} training days and "
        f"{result.test_days} test days, {result.combinations} combinations each, "
        f"ranked by {result.metric}",
        "",
        "train                     test                    "
        + "  ".join(f"{id_:>14}" for id_ in ids)
        + "     train      test",
    ]
    for r in result.rounds:
        dates = f"{r.train[0]} .. {r.train[1]}  {r.test[0]} .. {r.test[1]}"
        if r.best is None:
            lines.append(f"{dates}  no combination could run")
            continue
        chosen = "  ".join(f"{r.best.params[id_]:>14g}" for id_ in ids)
        train_return = f"{r.best.metrics['total_return_pct']:+8.2f}%"
        if "error" in r.test_metrics:
            lines.append(f"{dates}  {chosen}  {train_return}  error: {r.test_metrics['error']}")
        else:
            lines.append(
                f"{dates}  {chosen}  {train_return}  {r.test_metrics['total_return_pct']:+8.2f}%"
            )
    m = result.metrics
    lines.append("")
    if m is None:
        lines.append("the test parts cannot be joined: a round has no result")
    else:
        lines.append(
            f"test parts joined: return {m['total_return_pct']:+.2f}%  drawdown "
            f"{m['max_drawdown_pct']:+.2f}%  trades {m['num_trades']}  buy & hold "
            f"{m['buy_and_hold_pct']:+.2f}%"
        )
    return "\n".join(lines)


def format_search(result: SearchResult, top: int = 10) -> str:
    """The best ``top`` combinations by the search metric, and the test part if any."""
    train, test = result.train, result.test
    lines = [
        f"{len(result.combinations)} combinations on {train[0]} .. {train[1]}, "
        f"ranked by {result.metric}"
    ]
    ran = [c for c in result.combinations if c.metrics is not None]
    failed = len(result.combinations) - len(ran)
    if failed:
        lines.append(f"{failed} combination(s) could not run")
    ranked = sorted(
        ran,
        key=lambda c: (c.metrics[result.metric] is None, -(c.metrics[result.metric] or 0)),
    )
    ids = result.varied or tuple(p.id for p in result.parameters)
    lines += ["", "  ".join(f"{id_:>14}" for id_ in ids) + "    return  drawdown  trades"]
    for combination in ranked[:top]:
        m = combination.metrics
        lines.append(
            "  ".join(f"{combination.params[id_]:>14g}" for id_ in ids)
            + f"  {m['total_return_pct']:+7.2f}%  {m['max_drawdown_pct']:+7.2f}%  "
            + f"{m['num_trades']:6d}"
        )
    if test is not None and result.best is not None:
        tm = result.test_metrics
        lines += ["", f"test {test[0]} .. {test[1]} with the best combination:"]
        if "error" in tm:
            lines.append(f"  error: {tm['error']}")
        else:
            lines.append(
                f"  return {tm['total_return_pct']:+.2f}%  drawdown {tm['max_drawdown_pct']:+.2f}%"
                f"  trades {tm['num_trades']}  buy & hold {tm['buy_and_hold_pct']:+.2f}%"
            )
    return "\n".join(lines)


def format_report(strategy: Strategy, result: BacktestResult) -> str:
    lines = [
        f"{strategy.asset} {strategy.timeframe}  {strategy.start} .. {strategy.end}  "
        f"{strategy.direction}",
        "",
        f"Total return   {result.total_return_pct:+10.2f} %",
        f"Buy & hold     {result.buy_and_hold_pct:+10.2f} %",
        f"Max drawdown   {result.max_drawdown_pct:+10.2f} %",
        f"Trades         {result.num_trades:10d}",
        f"Final equity   {result.final_equity:12,.2f}",
    ]
    if result.trades:
        lines += [
            "",
            f"{'#':>3}  {'entry':10}  {'price':>12}  {'exit':10}  {'price':>12}  "
            f"{'return':>8}  reason",
        ]
        for number, trade in enumerate(result.trades, start=1):
            lines.append(
                f"{number:>3}  {trade.entry_time:%Y-%m-%d}  {trade.entry_price:12.4f}  "
                f"{trade.exit_time:%Y-%m-%d}  {trade.exit_price:12.4f}  "
                f"{trade.return_pct:+7.2f}%  {trade.exit_reason}"
            )
    return "\n".join(lines)
