import {
  AreaSeries,
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  LineSeries,
  LineStyle,
  type UTCTimestamp,
} from "lightweight-charts";
import { type RefObject, useEffect, useRef } from "react";

import type { RunResult } from "../api/types";
import { formatPrice } from "../format";
import { useTheme } from "../theme";

// Indicator lines take the colors --line-1 ... --line-6 (styles.css), in order.
export const LINE_COLORS = 6;

export function lineColor(index: number): string {
  return `var(--line-${(index % LINE_COLORS) + 1})`;
}

function cssColor(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

const time = (seconds: number) => seconds as UTCTimestamp;

interface Props {
  result: RunResult;
  timeframe: string | undefined;
  locale: string;
  // Set while the chart exists, so the trades table can scroll it to a trade.
  chartRef: RefObject<IChartApi | null>;
}

// Candles, indicator lines, stop loss and take profit levels, buy and sell markers, and the
// equity curve in a second pane below.
export function ResultChart({ result, timeframe, locale, chartRef }: Props) {
  const container = useRef<HTMLDivElement>(null);
  // Colors come from CSS, so a theme change draws the chart again.
  const theme = useTheme();

  useEffect(() => {
    if (container.current === null) return;
    const color = cssColor;
    const chart = createChart(container.current, {
      autoSize: true,
      layout: {
        background: { color: color("--surface") },
        textColor: color("--muted"),
        panes: { separatorColor: color("--border") },
      },
      grid: { vertLines: { color: color("--border") }, horzLines: { color: color("--border") } },
      rightPriceScale: { borderColor: color("--border") },
      // A tiny minimum bar spacing lets fitContent show the whole window, even 50 000 candles.
      timeScale: { borderColor: color("--border"), timeVisible: timeframe !== "1d", minBarSpacing: 0.001 },
      localization: { locale, priceFormatter: (value: number) => formatPrice(value, locale) },
    });

    const candles = chart.addSeries(CandlestickSeries, {
      upColor: color("--up"),
      downColor: color("--down"),
      borderVisible: false,
      wickUpColor: color("--up"),
      wickDownColor: color("--down"),
    });
    candles.setData(result.candles.map((c) => ({ ...c, time: time(c.time) })));
    // The default bottom margin pushes a price axis well below zero on a long uptrend.
    candles.priceScale().applyOptions({ scaleMargins: { top: 0.1, bottom: 0.05 } });

    Object.values(result.indicators).forEach((points, i) => {
      const line = chart.addSeries(LineSeries, {
        color: color(`--line-${(i % LINE_COLORS) + 1}`),
        lineWidth: 2,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
      line.setData(points.map((p) => ({ ...p, time: time(p.time) })));
    });

    // Stop loss and take profit of each trade as a dashed line from its entry to its exit. A
    // point's color applies to the segment that starts at it (whitespace does not break a line
    // in lightweight-charts 5), so the exit point is transparent: no line joins two trades.
    for (const [key, levelColor] of [
      ["stop_price", "--down"],
      ["take_profit_price", "--up"],
    ] as const) {
      const points = result.trades.flatMap((trade) => {
        const level = trade[key];
        if (level == null) return [];
        // The engine never enters on an exit candle (one action per candle), so times increase.
        return [
          { time: time(trade.entry_time), value: level },
          { time: time(trade.exit_time), value: level, color: "transparent" },
        ];
      });
      if (points.length === 0) continue;
      chart
        .addSeries(LineSeries, {
          color: color(levelColor),
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        })
        .setData(points);
    }

    createSeriesMarkers(
      candles,
      result.markers.map((marker) => {
        const buy = marker.side === "buy";
        return {
          time: time(marker.time),
          position: buy ? ("belowBar" as const) : ("aboveBar" as const),
          color: buy ? color("--up") : color("--down"),
          shape: buy ? ("arrowUp" as const) : ("arrowDown" as const),
        };
      }),
    );

    // Equity in a second pane: it shares the time axis, so scrolling and zooming stay in sync.
    const accent = color("--accent");
    chart
      .addSeries(
        AreaSeries,
        { lineColor: accent, topColor: `${accent}55`, bottomColor: `${accent}05`, lineWidth: 2, priceLineVisible: false },
        1,
      )
      .setData(result.equity.map((p) => ({ ...p, time: time(p.time) })));
    chart.panes()[0]?.setStretchFactor(3);
    chart.timeScale().fitContent();

    chartRef.current = chart;
    return () => {
      chartRef.current = null;
      chart.remove();
    };
  }, [result, timeframe, locale, chartRef, theme]);

  return <div className="chart" ref={container} />;
}
