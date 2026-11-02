# Manual test checklist (web app)

Run it before merging a frontend change. Start the server with
`python -m backtester serve` and open `http://127.0.0.1:8000`. The translation step needs
`DEEPSEEK_API_KEY` (a paid call); every other step works without it.

Tick each item; anything that does not match is a bug.

## Strategy screen

- [ ] Type "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30, sprzedawaj, gdy jest poniżej." and
      press **Przetłumacz**. The button shows that it is busy; the read-back appears.
- [ ] Fields the text did not mention carry the **sprawdź** badge; the timeframe, dates,
      costs, sizing and capital come from the server settings.
- [ ] Under the read-back, the **Wynik niezatwierdzony** card shows the metrics at once
      (+364,17 % for this text) and the history has one run with the **niezatwierdzone** badge.
- [ ] Without changes the bottom button says **Zatwierdź**; it opens the result, now approved,
      and the history still has one run. After changing a field it says **Zatwierdź i
      uruchom** and the card warns that the result is for the earlier version; changing the
      field back restores **Zatwierdź**.
- [ ] Opening an unapproved run from the history shows the yellow notice with the read-back
      and **Zatwierdź**, and no **Uruchom ponownie** until it is approved.
- [ ] Change a field (e.g. the start date): its badge disappears and the read-back updates.
- [ ] Set the start after the end: a Polish error appears under the field and **Zatwierdź i
      uruchom** is blocked.
- [ ] Type "Kupuj BTC, gdy MACD przetnie linię sygnału": the unsupported part is listed and
      the run is blocked.
- [ ] **Edytuj JSON**: change `"period": 15` to `10` and press **Zastosuj JSON**: the
      read-back shows SMA(10). Invalid JSON gives a readable Polish error.
- [ ] **…albo wklej gotowy JSON strategii** (empty screen): paste
      `examples/sol_sma15_sma30.json`; the read-back appears without a model call.

## Result screen

- [ ] **Zatwierdź i uruchom** on `examples/sol_sma15_sma30.json` opens `#/wynik/<id>` with
      +364,17 %, buy & hold +240,90 %, max drawdown −29,81 %, 15 trades (the reference numbers).
- [ ] The chart shows candles, SMA(15) and SMA(30), buy / sell markers and the equity pane on
      the same time axis; the numbers on the price axis use Polish formatting.
- [ ] Clicking a trade row moves the chart to that trade.
- [ ] **Uruchom ponownie** creates a new run with the same numbers.
- [ ] **Otwórz w edytorze** brings the strategy and its text back to the strategy screen.
- [ ] `#/wynik/999999` shows "nie ma uruchomienia nr 999999".
- [ ] An intraday run (e.g. SOLUSDT 4h, 2023-10-24 – 2026-10-23) shows "Godziny w UTC.", the
      whole window on the chart, hours on the time axis and in the trade table.
- [ ] BTCUSDT 1h, 2023-03-01 – 2023-04-30 shows the yellow **Luki w danych Binance (1)**
      notice: "24.03.2023 12:00 → 24.03.2023 14:00: brak 1 świecy".
- [ ] With a 5 % stop loss and a 10 % take profit the trade table shows "stop loss" and
      "take profit" exits.
- [ ] SOLUSDT 4h, 2023-10-24 – 2026-10-23, SMA15/SMA30, `risk_pct` 1, stop 2 %, take profit
      4 %: return −11,82 %; the notice above the metrics reads "Stop loss i take profit w jednej
      świecy: 5. Rozstrzygnięto na świecach 1m: 5 (najpierw take profit: 1, najpierw stop
      loss: 4)" and gives −14,41 % with the stop always assumed; the trade table shows the
      green badges "najpierw stop o 14:15 (1m)" (exit 2.03.2025 12:00) and "najpierw TP o
      20:16 (1m)" (exit 2.04.2025 20:00).
- [ ] The chart shows each trade's stop loss (red) and take profit (green) as dashed horizontal
      lines from its entry to its exit, never joined across trades; the legend names them.
- [ ] Sizing **% ryzyka** with value 2 and stop loss 1: the read-back shows "ryzyko 2% przy
      stopie 1% to pozycja 200% kapitału; powyżej 100% potrzebna jest dźwignia…" and the run
      is blocked. With stop loss 5 it reads "(pozycja 40% kapitału przy stopie 5%)".
- [ ] Interval 15m on a 3-year window: the read-back shows the Polish limit error (105216
      candles, limit 50000) and the run button is blocked.

- [ ] **Przeszukaj parametry** opens the search form with one row per parameter, named like
      "SMA (było 15)", each with from / to / step set to the current value.

## Parameter search

- [ ] From the SOL SMA15/SMA30 result: SMA (było 15) 5–30 step 5, SMA (było 30) 20–60 step
      10 shows "Kombinacji: 30 (limit 100000)"; a step of 0 marks the row red and disables
      **Start**; 1–400 step 1 on both (160 000) shows the limit in red. On a 15m window the
      limit is smaller (600 million / (the window candles + 4 000)).
- [ ] **Trening i test** shows the date about 70 % into the window, editable; **Start**
      opens `#/przeszukanie/<id>` with a progress bar, then the result.
- [ ] **Walk-forward** shows 365 / 90 days and "Rund: 9. Pierwszy test: 2024-10-23 –
      2025-01-20, ostatni: 2026-10-13 – 2026-10-23"; the counter reads "Kombinacji: 30 w
      każdej z 9 rund = 270 backtestów (limit 15273 na rundę)". Training 2000 days shows
      "trening 2000 dni nie zostawia miejsca na test w okresie 1096 dni" and disables
      **Start**.
- [ ] The walk-forward result (same ranges): joined tests +122,83 %, buy & hold −39,80 %,
      max drawdown −22,13 %, 11 trades, 9 rounds; "Wybory w rundach" lists 15 / 30 in 7 of 9;
      the equity chart has round numbers 1–9; **Backtest** in round 4 opens a run of
      2025-07-20 – 2025-10-17 with +21,22 %. The history row shows "walk-forward" and
      +122,83 % in the Test column.
- [ ] A search with more than 10 000 heatmap cells shows the note instead of the map, and
      **Pokaż …** in the table stops at 2000 rows.
- [ ] The result shows the best combination with Trening and Test rows, a heatmap (best cell
      framed) and the table of every combination; clicking a column header sorts it.
- [ ] **Backtest** on the 15 / 30 row opens a normal result with +364,17 % (the reference)
      and the text "Przeszukanie #<id>: SMA (było 15) = 15, SMA (było 30) = 30".
- [ ] **Przeszukania** in the top bar lists the searches with their status, best return and
      test return; a search left running when the server stopped shows **przerwane**.

## Search proposals (DeepSeek, one paid request per click)

- [ ] **Zaproponuj (DeepSeek)** on the SOL SMA15/SMA30 search form shows "Pytam model…",
      then 2-4 cards, each with a name, a reason and "Kombinacji: … · metryka: … · …"; the
      button then reads **Zaproponuj ponownie**.
- [ ] **Użyj tej propozycji** frames the card, fills from / to / step, the metric and the
      split (date, or walk-forward days with its rounds), and shows "Model: …" under each
      parameter it changed; a parameter the proposal leaves out is set to its current value.
- [ ] **Start** on a filled proposal runs it like a search typed by hand.
- [ ] Without a DeepSeek key on the server the card area shows "Model nie dał propozycji:"
      with the error; the form stays usable.

## History screen

- [ ] Runs are listed newest first; a failed run has the red **błąd** badge and its reason
      appears on hover.
- [ ] With more than 20 runs, **Starsze →** / **← Nowsze** page through them, and the browser
      back button returns to the previous page.
- [ ] Clicking a row opens its result; a failed run shows its Polish error message.

## Everywhere

- [ ] Light and dark system theme both stay readable.
- [ ] Phone width (about 390 px, browser developer tools): no sideways scrolling of the page;
      metric cards in two columns; the history table hides the period and trade count.
- [ ] The footer shows the "not investment advice" note and the TradingView attribution.
- [ ] The browser console shows no errors.
