// The API's JSON, as backtester/api.py builds it. Written by hand: most endpoints return a
// plain dict, so the OpenAPI schema does not describe their responses.

export interface Metrics {
  total_return_pct: number;
  max_drawdown_pct: number;
  num_trades: number;
  buy_and_hold_pct: number;
}

// A stored strategy may be a failed attempt, so every field can be missing.
export interface StoredStrategy {
  asset?: string;
  timeframe?: string;
  start?: string;
  end?: string;
  [field: string]: unknown;
}

// GET /api/runs: one row of the history (api._summary_json).
export interface RunSummary {
  id: number;
  created_at: string;
  status: "ok" | "error";
  approved: boolean;
  engine_version: string;
  input_text: string | null;
  strategy: StoredStrategy;
  summary: Metrics | null;
  error: string | null;
}

export interface RunsPage {
  total: number;
  runs: RunSummary[];
}
