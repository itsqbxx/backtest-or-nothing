# Engine rules

These rules define the backtest semantics. The engine must give the same results as
TextToQuant (reference numbers in [`tests/golden_results.json`](../tests/golden_results.json)).
Any change to a rule changes results, so it needs an explicit decision and an update here.

## Scope (Stage 1)

- Long only, at most one open position.
- Stop loss, take profit and `risk_pct` sizing: Stage 4 rules below. A position may not
  exceed the equity (`MAX_POSITION_PCT` = 100 in `schema.py`): leverage is not modelled yet.

## Execution

1. All decisions and fills happen at the candle close.
2. At most one action (entry or exit) per candle.

## Entry

3. Entry triggers on a **state change**: the combined entry condition (AND of all entry
   conditions) must be false on the previous candle and true on the current one.
4. If the combined entry condition is already true on the first candle of the window, the engine
   waits for the next fresh signal.

## Exit

5. A position is closed at the close of a candle on which at least one exit condition is true
   (OR, evaluated on state).
6. If an entry signal and an exit signal fall on the same candle, the engine does nothing.
7. A position still open at the end of the window is closed at the last close.

## Costs

8. Every trade, entry and exit, costs `fee_pct + slippage_pct` percent of its value. The exit
   is charged on the position's value at entry, not at exit, to match TextToQuant
   (decision 4).

## Indicators and warmup

9. Indicators are computed with a warmup of at least 300 candles before `start`
   (`WARMUP_BARS` in `backtester/engine.py`).
10. `close`: the candle close.
11. `sma(n)`: rolling mean of the last `n` closes.
12. `ema(n)`: `close.ewm(span=n, adjust=False).mean()` (pandas).
13. `rsi(n)`: Wilder's RSI, smoothing with `alpha = 1/n`.

## Metrics

14. `total_return_pct` = (final equity / initial capital − 1) × 100.
15. `max_drawdown_pct` = the lowest value of (equity / running peak equity − 1) × 100 over every
    close in the window. A negative number (0 when there is no drawdown).
16. `buy_and_hold_pct` = (last close / first close of the window − 1) × 100, without costs.

## Stage 4 rules

17. `risk_pct` sizing: position value = equity × `risk_pct` / `stop_loss_pct`.
18. Stop loss and take profit are checked against the candle low / high.
19. If both are hit within one candle, the 1m candles inside it decide which came first
    (engine 1.2.0, decision 14); if both fall in the same minute, assume the stop loss.
20. If the price gaps through the level, the fill is at the candle open.

How the engine applies them (decided with the user on 2026-10-28):

- A level reached inside the candle fills exactly at the level price; costs are charged as
  on every exit (decision 4), so slippage stays a cost, not a price move.
- A candle that opens beyond a level fills at the open (rule 20). The open is the candle's
  first price, so that level was reached first, even if the candle later reaches the other
  one too; rule 19 applies only when the open is between the two levels.
- A trade closed under rule 19 carries `both_levels_hit`, `levels_resolution` (`"1m"` or
  `"same_minute"`) and `resolution_minute`; the result screen counts these trades and marks
  them in the trade table.
- A level exit happens during the candle, so it comes before an exit signal at the close.
  It is the candle's one action (rule 2): no entry on that candle, even on a fresh signal.
- The equity on that candle is the cash after the exit. The drawdown still uses closes only
  (rule 15), not the low inside a candle.

## Decisions

The rules above left these points open. They were decided with the user in Step 3 (Stage 1).

1. **First candle of the window.** No entry is possible on the first window candle, even if the
   condition was false on the last warmup candle.
2. **Rule 6 applies in both states.** Flat: an exit condition that is true blocks a fresh entry.
   In a position: a fresh entry signal blocks the exit on that candle.
3. **Lost signals.** A blocked entry signal is not carried over; the engine waits for the next
   false → true change.
4. **Cost model.** With `c = (fee_pct + slippage_pct) / 100` and allocation
   `A = equity × sizing.value / 100`: entry notional `= A / (1 + c)`, entry cost
   `= notional × c`, units `= notional / close`, so cash never goes negative. Exit: proceeds
   `= units × close`, exit cost `= notional × c` (the entry notional, not the proceeds). So a
   round trip always costs `2 × c × notional`, whatever the exit price. The fill price is the
   close; slippage is a cost, not a price move.
   The user chose this on 2026-10-25 to match TextToQuant: charging the exit cost on the
   proceeds (the literal reading of rule 8) gave +363.72 % for SOL instead of +364.16 %.
5. **Equity on a trade candle** is recorded after the trade, costs included.
6. **num_trades** counts round trips (entry + exit), including the forced close at the end.
7. **Comparisons.** `above` / `below` are strict; `crosses_above` is `prev left ≤ prev right` and
   `left > right`; `crosses_below` is `prev left ≥ prev right` and `left < right`.
8. **Warmup length.** The engine requires at least `WARMUP_BARS` candles before `start`; the CLI
   and the tests load exactly `WARMUP_BARS`. `ema` and `rsi` are recursive, so a different
   warmup length gives slightly different values.
9. **RSI.** Gains and losses are smoothed with `ewm(alpha=1/n, adjust=False)`, seeded with the
   first price change. When the average loss is 0, RSI = 100 (this includes a flat series).
10. **Missing indicator values.** Every indicator with a period is NaN until it has `n`
    observations (pandas `min_periods=n`; the values themselves are unchanged). A NaN on any
    candle from two candles before `start` to `end` is an error, not a false condition. So a
    period longer than the warmup is an error.
11. **Last candle.** No entry on the last window candle: it would be closed again on the same
    candle (rules 2 and 7).
12. **Entry candle.** Stop loss and take profit are not checked on the entry candle, because
    the entry fills at its close.
13. **Gaps in the data** (decided with the user on 2026-10-28). Binance has no candles for
    some exchange outages (e.g. BTCUSDT 2023-03-24 12:00–14:00 UTC on 1h). The engine works
    on the candles it gets, in order: the candles around a gap count as consecutive for the
    indicators, the entry state change and the equity curve. Every result lists the gaps in
    `data_gaps` and the result screen warns about them. The alternative, refusing the
    window, would make long intraday windows unavailable.

14. **Rule 19 on 1m candles** (decided with the user on 2026-10-29; engine 1.2.0). Before,
    a candle that reached both levels always assumed the stop. Now the engine walks the 1m
    candles of that candle in order: the first one that reaches a level decides, filled
    like a candle (at the level, or at its open when it opens beyond it); one that reaches
    both still assumes the stop. Stop or take profit, the exit is on the same candle, so the
    trades and their times do not change, only exit prices (and through the equity, later
    position sizes). `pipeline.run_with_minutes` therefore runs the engine once to find
    these candles, downloads their 1m candles (`data.load_minute_candles`, not cached) and
    runs it again; the engine stays pure. 1m candles that reach neither level contradict
    their candle and are an error. Every result also reports `stop_first_return_pct`, the
    return with the stop always assumed, for comparison. Always on, not a strategy option:
    nobody would choose the cruder assumption.

## Known differences from TextToQuant

- Rule 19 (decision 14): TextToQuant does not document what it does when one candle reaches
  both levels; the engine before 1.2.0 assumed the stop. Results can differ only on trades
  with `both_levels_hit`, so only in strategies with both a stop loss and a take profit.
  Neither reference run has such a trade. Measured on SOLUSDT 4h, SMA15/SMA30, stop 2 %,
  take profit 4 %, `risk_pct` 1 (2023-10-24 .. 2026-10-23): 5 of 123 trades, one of them
  take profit first; return −11.82 % instead of −14.41 % with the stop assumed.

SOL SMA15/SMA30 (`examples/sol_sma15_sma30.json`):

| Metric | Engine | TextToQuant | Tolerance |
|---|---|---|---|
| total return | +364.17 % | +364.16 % | ±1.0 |
| max drawdown | −29.81 % | −29.83 % | ±0.5 |
| trades | 15 | 15 | exact |
| buy & hold | +240.90 % | +240.90 % | ±0.1 |

- Total return: without costs the engine gives +373.57 %. With the exit cost charged on the
  exit value it gave +363.72 %; charged on the entry value (decision 4) it gives +364.17 %.
  This is the only cost variant tried that reproduces TextToQuant, so TextToQuant very probably
  charges the exit cost this way. It is one reference only, so a second one should confirm it.
- The 0.02 pp drawdown gap is not explained yet; the cost variant does not change the drawdown.
- Entering on state instead of on state change gives +1398 % with 16 trades, which confirms the
  hint in the golden file.

BTC EMA(50) with a 5 % stop and `risk_pct` 1 (`examples/btc_ema50_stop5.json`); tolerances
decided with the user on 2026-10-28, tight on purpose so that any engine change shows:

| Metric | Engine | TextToQuant | Tolerance |
|---|---|---|---|
| total return | +17.563 % | +17.568 % | ±0.1 |
| max drawdown | −22.609 % | −22.620 % | ±0.1 |
| trades | 2 | 2 | exact |

- Same trades: entry 2024-01-15, stop-out 2024-01-19; entry 2024-01-26, closed at the end.
  TextToQuant risks 1 % of the equity at entry (position about 20 000 of 100 000), which is
  rule 17.
- The trade list of this run (TextToQuant execution model v5) shows a different cost model
  from decision 4: slippage moves the fill price (entry × 1.0002, exit × 0.9998, the stop
  fill too) and the fee is charged on the actual entry and exit values. With a 20 % position
  this changes the result by a few dollars only. It contradicts the reading of the SOL
  reference above, so the two references do not settle how TextToQuant charges costs;
  decision 4 stays until the user decides otherwise.
