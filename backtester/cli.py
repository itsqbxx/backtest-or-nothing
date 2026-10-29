"""Command line interface: ``python -m backtester run|describe|translate|serve ...``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
import uvicorn

from backtester.data import DEFAULT_CACHE_DIR, DataError, find_gaps, load_candles
from backtester.describe import describe
from backtester.engine import WARMUP_BARS, BacktestResult
from backtester.pipeline import run_with_minutes
from backtester.schema import Strategy, StrategyValidationError, parse_strategy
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
