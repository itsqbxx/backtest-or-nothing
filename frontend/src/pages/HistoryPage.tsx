import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useNavigate, useParams } from "react-router";

import { api, type ApiResult } from "../api/client";
import type { RunSummary, RunsPage } from "../api/types";
import { Notice, useApiMessage } from "../components/Notice";
import { formatDateTime, formatPct, signClass, useLocale } from "../format";

export const HISTORY_PAGE = 20;

export function HistoryPage() {
  const { t } = useTranslation();
  const page = Math.max(1, Math.floor(Number(useParams().page ?? 1)) || 1);
  const navigate = useNavigate();
  // The answer remembers its page, so a page change shows "loading" until its own answer.
  const [loaded, setLoaded] = useState<{ page: number; answer: ApiResult<RunsPage> } | null>(null);

  useEffect(() => {
    let current = true; // a later page change makes this answer stale
    void api<RunsPage>("GET", `/api/runs?limit=${HISTORY_PAGE}&offset=${(page - 1) * HISTORY_PAGE}`).then(
      (answer) => {
        if (current) setLoaded({ page, answer });
      },
    );
    return () => {
      current = false;
    };
  }, [page]);

  const answer = loaded?.page === page ? loaded.answer : null;
  if (answer === null) {
    return (
      <>
        <h1>{t("history.title")}</h1>
        <p className="loading">{t("history.loading")}</p>
      </>
    );
  }
  if (!answer.ok) {
    return (
      <>
        <h1>{t("history.title")}</h1>
        <Notice kind="error" title={t("history.loadFailed")} items={answer.errors} />
      </>
    );
  }
  const { total, runs } = answer.data;
  if (total === 0) {
    return (
      <>
        <h1>{t("history.title")}</h1>
        <section className="card">
          <p>{t("history.empty")}</p>
          <Link to="/strategia">{t("history.describeFirst")}</Link>
        </section>
      </>
    );
  }
  const pages = Math.ceil(total / HISTORY_PAGE);
  if (runs.length === 0) return <Navigate to={`/historia/${pages}`} replace />; // e.g. an old link past the end
  const first = (page - 1) * HISTORY_PAGE + 1;
  return (
    <>
      <h1>{t("history.title")}</h1>
      <section className="card">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{t("history.columns.id")}</th>
                <th>{t("history.columns.createdAt")}</th>
                <th>{t("history.columns.asset")}</th>
                <th className="wide">{t("history.columns.window")}</th>
                <th className="num">{t("history.columns.return")}</th>
                <th className="num wide">{t("history.columns.trades")}</th>
                <th>{t("history.columns.status")}</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <HistoryRow key={run.id} run={run} onOpen={() => void navigate(`/wynik/${run.id}`)} />
              ))}
            </tbody>
          </table>
        </div>
        <div className="actions pager">
          <button className="secondary" disabled={page <= 1} onClick={() => void navigate(`/historia/${page - 1}`)}>
            {t("history.newer")}
          </button>
          <span className="muted small">
            {t("history.range", { first, last: first + runs.length - 1, total })}
          </span>
          <button
            className="secondary"
            disabled={page >= pages}
            onClick={() => void navigate(`/historia/${page + 1}`)}
          >
            {t("history.older")}
          </button>
        </div>
      </section>
    </>
  );
}

function HistoryRow({ run, onOpen }: { run: RunSummary; onOpen: () => void }) {
  const { t } = useTranslation();
  const locale = useLocale();
  const translate = useApiMessage();
  const { strategy: s, summary: metrics } = run;
  return (
    <tr
      className="clickable"
      title={run.status === "ok" ? t("history.showResult") : translate(run.error ?? "")}
      onClick={onOpen}
    >
      <td>
        {/* The row is clickable; the link makes it reachable with the keyboard too. */}
        <Link to={`/wynik/${run.id}`} onClick={(event) => event.stopPropagation()}>
          {run.id}
        </Link>
      </td>
      <td className="when">{formatDateTime(run.created_at, locale)}</td>
      <td>{s.asset ?? "?"}</td>
      <td className="wide">
        {s.start} – {s.end}
      </td>
      <td className={`num ${metrics ? signClass(metrics.total_return_pct) : ""}`}>
        {metrics ? formatPct(metrics.total_return_pct, locale) : "–"}
      </td>
      <td className="num wide">{metrics ? metrics.num_trades : "–"}</td>
      <td>
        {run.status === "ok" ? (
          <span className="muted">{t("history.ok")}</span>
        ) : (
          <span className="badge missing">{t("history.failed")}</span>
        )}
        {!run.approved && (
          <>
            {" "}
            <span className="badge check" title={t("history.unapprovedTitle")}>
              {t("history.unapproved")}
            </span>
          </>
        )}
      </td>
    </tr>
  );
}
