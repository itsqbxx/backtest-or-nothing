"""Command line interface: ``python -m backtester run <strategy.json>``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

from backtester.data import DEFAULT_CACHE_DIR, DataError, load_candles
from backtester.describe import describe
from backtester.engine import WARMUP_BARS, BacktestResult, run_backtest
from backtester.schema import Strategy, StrategyValidationError, parse_strategy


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
    args = parser.parse_args(argv)
    if args.command == "describe":
        return _describe(args.strategy)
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
        )
        result = run_backtest(strategy, candles)
    except (DataError, httpx.HTTPError, ValueError, NotImplementedError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(format_report(strategy, result))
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
