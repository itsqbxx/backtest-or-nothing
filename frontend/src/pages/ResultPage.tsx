import type { IChartApi, UTCTimestamp } from "lightweight-charts";
import { type RefObject, useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate, useParams } from "react-router";

import { api, type ApiResult } from "../api/client";
import type { Run, RunResult, Trade } from "../api/types";
import { legacyUrl } from "../components/LegacyRedirect";
import { Notice } from "../components/Notice";
import { lineColor, ResultChart } from "../components/ResultChart";
import {
  formatDateTime,
  formatMinute,
  formatMoment,
  formatNumber2,
  formatPct,
  formatPrice,
  signClass,
  TIMEFRAME_SECONDS,
  useLocale,
} from "../format";

export function ResultPage() {
  const { t } = useTranslation();
  const id = Number(useParams().id);
  // The answer remembers its run and version, so a change shows "loading" until its answer.
  const [loaded, setLoaded] = useState<{ key: string; answer: ApiResult<Run> } | null>(null);
  const [version, setVersion] = useState(0); // bumped to load the run again (after approval)
  const key = `${id}/${version}`;

  useEffect(() => {
    let current = true;
    void api<Run>("GET", `/api/runs/${id}`).then((answer) => {
      if (current) setLoaded({ key: `${id}/${version}`, answer });
    });
    return () => {
      current = false;
    };
  }, [id, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const answer = loaded?.key === key ? loaded.answer : null;
  return (
    <>
      <h1>{t("result.title", { id })}</h1>
      {answer === null ? (
        <p className="loading">{t("result.loading")}</p>
      ) : !answer.ok ? (
        <Notice kind="error" title={t("result.loadFailed")} items={answer.errors} />
      ) : (
        <RunView run={answer.data} onApproved={reload} />
      )}
    </>
  );
}

function RunView({ run, onApproved }: { run: Run; onApproved: () => void }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const s = run.strategy;
  const chartRef = useRef<IChartApi | null>(null);
  const unapproved = run.status === "ok" && !run.approved;
  const result = run.status === "ok" ? run.result : null;
  return (
    <>
      <p className="muted">
        {t("result.header", {
          asset: s.asset,
          timeframe: s.timeframe,
          start: s.start,
          end: s.end,
          createdAt: formatDateTime(run.created_at, locale),
        })}
      </p>
      {run.input_text && <p className="muted small">{t("result.inputText", { text: run.input_text })}</p>}
      {s.timeframe !== "1d" && <p className="muted small">{t("result.utc")}</p>}
      {unapproved && <ApprovalNotice run={run} onApproved={onApproved} />}
      {result === null ? (
        <Notice kind="error" title={t("result.failed")} items={[run.error ?? ""]} />
      ) : (
        <>
          <GapsNotice result={result} timeframe={s.timeframe} />
          <BothLevelsNotice result={result} />
          <MetricCards result={result} initialCapital={s.initial_capital} />
          <section className="card">
            <Legend result={result} />
            <ResultChart result={result} timeframe={s.timeframe} locale={locale} chartRef={chartRef} />
          </section>
          <TradesTable trades={result.trades} timeframe={s.timeframe} chartRef={chartRef} />
        </>
      )}
      <Actions run={run} unapproved={unapproved} />
    </>
  );
}

function Actions({ run, unapproved }: { run: Run; unapproved: boolean }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  // Runs the stored strategy again as a new run (same JSON; data or engine may have changed).
  async function rerun() {
    setBusy(true);
    const answer = await api<{ run_id: number }>("POST", "/api/backtest", {
      strategy: run.strategy,
      input_text: run.input_text,
    });
    setBusy(false);
    if (answer.ok) void navigate(`/wynik/${answer.data.run_id}`);
    else setErrors(answer.errors);
  }

  return (
    <div>
      <Notice kind="error" title={t("result.rerunFailed")} items={errors} />
      <div className="actions">
        {/* An unapproved strategy is approved first; running it again would skip that check. */}
        {!unapproved && (
          <button disabled={busy} onClick={() => void rerun()}>
            {busy ? t("result.rerunning") : t("result.rerun")}
          </button>
        )}
        {!unapproved && run.status === "ok" && (
          <button className="secondary" onClick={() => void navigate(`/przeszukaj/${run.id}`)}>
            {t("result.search")}
          </button>
        )}
        {/* The editor is the strategy screen, which has not moved yet. */}
        <a className="button secondary" href={legacyUrl(`/wynik/${run.id}`, "")}>
          {t("result.openInEditor")}
        </a>
      </div>
    </div>
  );
}

// For a run stored right after a translation: the read-back to check, and the approve button.
function ApprovalNotice({ run, onApproved }: { run: Run; onApproved: () => void }) {
  const { t } = useTranslation();
  const [description, setDescription] = useState<ApiResult<{ description: string }> | null>(null);
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    let current = true;
    void api<{ description: string }>("POST", "/api/describe", { strategy: run.strategy }).then((answer) => {
      if (current) setDescription(answer);
    });
    return () => {
      current = false;
    };
  }, [run.strategy]);

  async function approve() {
    setBusy(true);
    const answer = await api("POST", `/api/runs/${run.id}/approve`);
    setBusy(false);
    if (answer.ok) onApproved();
    else setErrors(answer.errors);
  }

  return (
    <section className="notice warn">
      <strong>{t("result.approval.title")}</strong>
      {t("result.approval.body")}
      {description !== null &&
        (description.ok ? (
          <pre className="readback">{description.data.description}</pre>
        ) : (
          <Notice kind="error" title={t("result.approval.describeFailed")} items={description.errors} />
        ))}
      <Notice kind="error" title={t("result.approval.approveFailed")} items={errors} />
      <div className="actions">
        {/* Approving before the read-back is shown would approve a strategy nobody read. */}
        <button disabled={busy || description?.ok !== true} onClick={() => void approve()}>
          {busy ? t("result.approval.approving") : t("result.approval.approve")}
        </button>
      </div>
    </section>
  );
}

// Binance has no candles for some stretches (exchange outages); the engine joins the candles
// around a gap as if they were consecutive, so the result is shown with this warning.
function GapsNotice({ result, timeframe }: { result: RunResult; timeframe: string | undefined }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const gaps = result.data_gaps ?? [];
  if (gaps.length === 0) return null;
  const shown = gaps.slice(0, 5).map((gap) =>
    t("result.gaps.item", {
      after: formatMoment(gap.after, timeframe, locale),
      before: formatMoment(gap.before, timeframe, locale),
      missing: t("result.gaps.candles", { count: gap.missing_candles }),
    }),
  );
  if (gaps.length > 5) shown.push(t("result.gaps.more", { count: gaps.length - 5 }));
  return (
    <div className="notice warn">
      <strong>{t("result.gaps.title", { count: gaps.length })}</strong>
      {t("result.gaps.body")}
      <ul>
        {shown.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

// "1m" when the 1m candles decided; "assumed" when there were none (an engine before 1.2.0).
function resolutionOf(trade: Trade): "1m" | "same_minute" | "assumed" {
  return trade.levels_resolution ?? "assumed";
}

function BothLevelsNotice({ result }: { result: RunResult }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const flagged = result.trades.filter((trade) => trade.both_levels_hit);
  if (flagged.length === 0) return null;
  const count = (resolution: string) => flagged.filter((trade) => resolutionOf(trade) === resolution).length;
  const decided = flagged.filter((trade) => resolutionOf(trade) === "1m");
  const takeFirst = decided.filter((trade) => trade.exit_reason === "take_profit").length;
  const parts: string[] = [];
  if (decided.length) {
    parts.push(
      t("result.bothLevels.decided", { count: decided.length, takeFirst, stopFirst: decided.length - takeFirst }),
    );
  }
  if (count("same_minute")) parts.push(t("result.bothLevels.sameMinute", { count: count("same_minute") }));
  if (count("assumed")) parts.push(t("result.bothLevels.assumed", { count: count("assumed") }));
  const { stop_first_return_pct: stopFirst, total_return_pct: total } = result.metrics;
  if (stopFirst != null && stopFirst !== total) {
    parts.push(t("result.bothLevels.stopFirstReturn", { value: formatPct(stopFirst, locale) }));
  }
  return (
    <div className={decided.length === flagged.length ? "notice info" : "notice warn"}>
      <strong>{t("result.bothLevels.title", { count: flagged.length })}</strong>
      {parts.join(" ")}
      {t("result.bothLevels.marked")}
    </div>
  );
}

function MetricCards({ result, initialCapital }: { result: RunResult; initialCapital: number | undefined }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const m = result.metrics;
  const card = (label: string, value: string, className = "") => (
    <div className="metric" key={label}>
      <div className="muted small">{label}</div>
      <div className={`metric-value ${className}`}>{value}</div>
    </div>
  );
  return (
    <section className="metrics">
      {card(t("result.metrics.return"), formatPct(m.total_return_pct, locale), signClass(m.total_return_pct))}
      {card(t("result.metrics.buyAndHold"), formatPct(m.buy_and_hold_pct, locale), signClass(m.buy_and_hold_pct))}
      {card(t("result.metrics.maxDrawdown"), formatPct(m.max_drawdown_pct, locale), signClass(m.max_drawdown_pct))}
      {card(t("result.metrics.trades"), String(m.num_trades))}
      {card(
        t("result.metrics.finalEquity", { capital: initialCapital === undefined ? "?" : formatPrice(initialCapital, locale) }),
        formatNumber2(m.final_equity, locale),
      )}
    </section>
  );
}

function Legend({ result }: { result: RunResult }) {
  const { t } = useTranslation();
  return (
    <div className="legend small">
      {Object.keys(result.indicators).map((label, i) => (
        <span key={label}>
          <i style={{ background: lineColor(i) }} />
          {label.toUpperCase()}
        </span>
      ))}
      <span>
        <b className="up">▲</b>
        {t("result.legend.buy")}
      </span>
      <span>
        <b className="down">▼</b>
        {t("result.legend.sell")}
      </span>
      {result.trades.some((trade) => trade.stop_price != null) && (
        <span>
          <b className="down">- -</b>
          {t("result.legend.stopLoss")}
        </span>
      )}
      {result.trades.some((trade) => trade.take_profit_price != null) && (
        <span>
          <b className="up">- -</b>
          {t("result.legend.takeProfit")}
        </span>
      )}
      <span className="muted">{t("result.legend.equityPane")}</span>
    </div>
  );
}

function BothLevelsBadge({ trade }: { trade: Trade }) {
  const { t } = useTranslation();
  const locale = useLocale();
  if (!trade.both_levels_hit) return null;
  const resolution = resolutionOf(trade);
  const minute = trade.resolution_minute == null ? "?" : formatMinute(trade.resolution_minute, locale);
  const text =
    resolution === "1m"
      ? t(trade.exit_reason === "take_profit" ? "result.bothLevels.badgeTakeFirst" : "result.bothLevels.badgeStopFirst", {
          minute,
        })
      : resolution === "same_minute"
        ? t("result.bothLevels.badgeSameMinute")
        : t("result.bothLevels.badgeAssumed");
  const hint = {
    "1m": t("result.bothLevels.hint1m"),
    same_minute: t("result.bothLevels.hintSameMinute"),
    assumed: t("result.bothLevels.hintAssumed"),
  }[resolution];
  return (
    <>
      {" "}
      <span className={resolution === "1m" ? "badge ok" : "badge check"} title={hint}>
        {text}
      </span>
    </>
  );
}

function TradesTable({
  trades,
  timeframe,
  chartRef,
}: {
  trades: Trade[];
  timeframe: string | undefined;
  chartRef: RefObject<IChartApi | null>;
}) {
  const { t } = useTranslation();
  const locale = useLocale();
  if (trades.length === 0) {
    return (
      <section className="card">
        <p className="muted">{t("result.trades.none")}</p>
      </section>
    );
  }
  const candle = TIMEFRAME_SECONDS[timeframe ?? "1d"] ?? 86400;
  function show(trade: Trade) {
    // The trade with some context around it.
    const margin = Math.max(5 * candle, (trade.exit_time - trade.entry_time) / 2);
    chartRef.current?.timeScale().setVisibleRange({
      from: (trade.entry_time - margin) as UTCTimestamp,
      to: (trade.exit_time + margin) as UTCTimestamp,
    });
    document.querySelector(".chart")?.closest(".card")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
  return (
    <section className="card">
      <h2>{t("result.trades.title")}</h2>
      <p className="muted small">
        {t("result.trades.hint")}
        {/* The table shows a candle's open time, like the chart; the fill is at its close. */}
        {timeframe !== "1d" && t("result.trades.hintHours")}
      </p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>{t("result.trades.columns.id")}</th>
              <th>{t("result.trades.columns.entry")}</th>
              <th className="num">{t("result.trades.columns.price")}</th>
              <th>{t("result.trades.columns.exit")}</th>
              <th className="num">{t("result.trades.columns.price")}</th>
              <th className="num">{t("result.trades.columns.return")}</th>
              <th>{t("result.trades.columns.reason")}</th>
            </tr>
          </thead>
          <tbody>
            {trades.map((trade, i) => (
              <tr key={i} className="clickable" title={t("result.trades.showOnChart")} onClick={() => show(trade)}>
                <td>{i + 1}</td>
                <td>{formatMoment(trade.entry_time, timeframe, locale)}</td>
                <td className="num">{formatPrice(trade.entry_price, locale)}</td>
                <td>{formatMoment(trade.exit_time, timeframe, locale)}</td>
                <td className="num">{formatPrice(trade.exit_price, locale)}</td>
                <td className={`num ${signClass(trade.return_pct)}`}>{formatPct(trade.return_pct, locale)}</td>
                <td className="muted">
                  {t(`result.trades.reasons.${trade.exit_reason}`)}
                  <BothLevelsBadge trade={trade} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
