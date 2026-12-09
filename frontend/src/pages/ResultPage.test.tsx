import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Run, Trade } from "../api/types";
import { routes } from "../routes";
import { fakeApi } from "../test/fakeApi";

// jsdom draws no canvas: the chart library is replaced by a recorder.
const chart = vi.hoisted(() => ({
  series: [] as { kind: string; data: unknown[]; pane?: number }[],
  markers: [] as unknown[],
  visibleRange: null as unknown,
  removed: 0,
}));
vi.mock("lightweight-charts", () => {
  const api = {
    addSeries: (kind: string, _options: unknown, pane?: number) => {
      const entry = { kind, data: [] as unknown[], pane };
      chart.series.push(entry);
      return {
        setData: (data: unknown[]) => (entry.data = data),
        priceScale: () => ({ applyOptions: () => {} }),
      };
    },
    panes: () => [{ setStretchFactor: () => {} }],
    timeScale: () => ({
      fitContent: () => {},
      setVisibleRange: (range: unknown) => (chart.visibleRange = range),
    }),
    remove: () => (chart.removed += 1),
  };
  return {
    createChart: () => api,
    createSeriesMarkers: (_series: unknown, markers: unknown[]) => (chart.markers = markers),
    CandlestickSeries: "candles",
    LineSeries: "line",
    AreaSeries: "area",
    LineStyle: { Dashed: 2 },
  };
});

const DAY = 86400;
const T0 = 1699920000; // 2023-11-14 00:00 UTC

function trade(fields: Partial<Trade> = {}): Trade {
  return {
    entry_time: T0 + DAY,
    entry_price: 30.17,
    exit_time: T0 + 3 * DAY,
    exit_price: 33,
    return_pct: 9.24,
    exit_reason: "exit_signal",
    both_levels_hit: false,
    levels_resolution: null,
    resolution_minute: null,
    stop_price: null,
    take_profit_price: null,
    ...fields,
  };
}

function run(fields: Partial<Run> = {}): Run {
  return {
    id: 12,
    created_at: "2026-11-02T03:58:48+00:00",
    status: "ok",
    approved: true,
    engine_version: "1.2.0",
    input_text: "Kupuj SOL, gdy SMA 15 jest powyżej SMA 30",
    strategy: {
      asset: "SOLUSDT",
      timeframe: "1d",
      start: "2023-10-24",
      end: "2026-10-23",
      initial_capital: 100000,
    },
    summary: null,
    error: null,
    data_sha256: "abc",
    result: {
      data_gaps: [],
      metrics: {
        total_return_pct: 364.16,
        buy_and_hold_pct: 240.9,
        max_drawdown_pct: -29.83,
        num_trades: 1,
        final_equity: 464160.5,
        stop_first_return_pct: 364.16,
      },
      trades: [trade()],
      markers: [
        { time: T0 + DAY, side: "buy", price: 30.17 },
        { time: T0 + 3 * DAY, side: "sell", price: 33 },
      ],
      candles: [{ time: T0, open: 1, high: 2, low: 0.5, close: 1.5 }],
      equity: [{ time: T0, value: 100000 }],
      indicators: { "sma(15)": [{ time: T0, value: 1 }], "sma(30)": [{ time: T0, value: 1 }] },
    },
    ...fields,
  };
}

function show(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(<RouterProvider router={router} />);
  return router;
}

beforeEach(() => {
  chart.series = [];
  chart.markers = [];
  chart.visibleRange = null;
});

describe("ResultPage", () => {
  it("shows the metrics, the chart and the trades of a run", async () => {
    const fetchMock = fakeApi(() => ({ body: run() }));
    show("/wynik/12");

    expect(await screen.findByText("+364,16 %")).toHaveClass("up");
    expect(fetchMock).toHaveBeenCalledWith("/api/runs/12", expect.anything());
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Wynik #12");
    expect(screen.getByText(/SOLUSDT · 1d · 2023-10-24 – 2026-10-23 · uruchomiono/)).toBeInTheDocument();
    expect(screen.getByText("Opis: „Kupuj SOL, gdy SMA 15 jest powyżej SMA 30”")).toBeInTheDocument();
    expect(screen.queryByText("Godziny w UTC.")).toBeNull(); // daily candles have no hours
    expect(screen.getByText("-29,83 %")).toHaveClass("down");
    expect(screen.getByText("Kapitał końcowy (start 100 000)")).toBeInTheDocument();
    expect(screen.getByText("464 160,50")).toBeInTheDocument();
    expect(screen.getByText("SMA(15)")).toBeInTheDocument(); // legend
    // Candles, two indicator lines, and the equity in the second pane.
    expect(chart.series.map((s) => s.kind)).toEqual(["candles", "line", "line", "area"]);
    expect(chart.series[3]!.pane).toBe(1);
    expect(chart.markers).toHaveLength(2);
    const table = within(screen.getByRole("table"));
    expect(table.getByText("sygnał wyjścia")).toBeInTheDocument();
    expect(table.getByText("+9,24 %")).toBeInTheDocument();
  });

  it("scrolls the chart to a trade when its row is clicked", async () => {
    fakeApi(() => ({ body: run() }));
    show("/wynik/12");

    await userEvent.click(await screen.findByText("sygnał wyjścia"));
    // Five daily candles of context on each side of a two-day trade.
    expect(chart.visibleRange).toEqual({ from: T0 + DAY - 5 * DAY, to: T0 + 3 * DAY + 5 * DAY });
  });

  it("draws stop loss and take profit levels and explains a candle that reached both", async () => {
    const both = trade({
      exit_reason: "take_profit",
      both_levels_hit: true,
      levels_resolution: "1m",
      resolution_minute: T0 + DAY * 3 + 20 * 3600 + 16 * 60,
      stop_price: 28,
      take_profit_price: 33,
    });
    const body = run();
    body.strategy.timeframe = "4h";
    body.result!.trades = [both];
    body.result!.metrics.stop_first_return_pct = -3.5;
    fakeApi(() => ({ body }));
    show("/wynik/12");

    expect(await screen.findByText("Godziny w UTC.")).toBeInTheDocument();
    expect(screen.getByText(/Stop loss i take profit w jednej świecy: 1\./)).toBeInTheDocument();
    expect(screen.getByText(/najpierw take profit: 1, najpierw stop loss: 0/)).toBeInTheDocument();
    expect(screen.getByText(/zwrot wyniósłby -3,50 %/)).toBeInTheDocument();
    expect(screen.getByText("najpierw TP o 20:16 (1m)")).toHaveClass("badge ok");
    // Candles, two indicators, the stop and the take-profit lines, the equity.
    expect(chart.series.map((s) => s.kind)).toEqual(["candles", "line", "line", "line", "line", "area"]);
    expect(chart.series[3]!.data).toEqual([
      { time: both.entry_time, value: 28 },
      { time: both.exit_time, value: 28, color: "transparent" },
    ]);
  });

  it("warns about gaps in the Binance data, with the Polish plural", async () => {
    const body = run();
    body.result!.data_gaps = [
      { after: T0, before: T0 + 2 * DAY, missing_candles: 1 },
      { after: T0 + 10 * DAY, before: T0 + 14 * DAY, missing_candles: 3 },
    ];
    fakeApi(() => ({ body }));
    show("/wynik/12");

    expect(await screen.findByText(/Luki w danych Binance \(2\)/)).toBeInTheDocument();
    expect(screen.getByText(/brak 1 świecy$/)).toBeInTheDocument();
    expect(screen.getByText(/brak 3 świec$/)).toBeInTheDocument();
  });

  it("shows the read-back of an unapproved run and approves it", async () => {
    let approved = false;
    const fetchMock = fakeApi((path) => {
      if (path === "/api/describe") return { body: { description: "SOLUSDT, świece dzienne…" } };
      if (path === "/api/runs/12/approve") {
        approved = true;
        return { body: { id: 12, approved: true } };
      }
      return { body: run({ approved }) };
    });
    show("/wynik/12");

    expect(await screen.findByText("SOLUSDT, świece dzienne…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Uruchom ponownie" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Zatwierdź" }));
    expect(await screen.findByRole("button", { name: "Uruchom ponownie" })).toBeInTheDocument();
    expect(screen.queryByText("SOLUSDT, świece dzienne…")).toBeNull();
    expect(fetchMock).toHaveBeenCalledWith("/api/runs/12/approve", expect.objectContaining({ method: "POST" }));
  });

  it("runs the strategy again and opens the new run", async () => {
    const fetchMock = fakeApi((path) => (path === "/api/backtest" ? { body: { run_id: 13 } } : { body: run() }));
    const router = show("/wynik/12");

    await userEvent.click(await screen.findByRole("button", { name: "Uruchom ponownie" }));
    expect(router.state.location.pathname).toBe("/wynik/13");
    const [, options] = fetchMock.mock.calls.find(([path]) => path === "/api/backtest")!;
    expect(JSON.parse((options as RequestInit).body as string)).toEqual({
      strategy: run().strategy,
      input_text: run().input_text,
    });
  });

  it("shows why a failed run failed, in Polish", async () => {
    fakeApi(() => ({ body: run({ status: "error", result: null, error: "Binance is unavailable: timeout" }) }));
    show("/wynik/12");

    expect(await screen.findByText("Binance jest niedostępny: timeout")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Przeszukaj parametry" })).toBeNull();
  });

  it("shows the API's error for an unknown run", async () => {
    fakeApi(() => ({ status: 404, body: { errors: ["run 99 not found"] } }));
    show("/wynik/99");

    expect(await screen.findByRole("alert")).toHaveTextContent("nie ma uruchomienia nr 99");
  });
});
