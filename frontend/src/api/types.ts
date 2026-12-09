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
  initial_capital?: number;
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

export type Timeframe = "15m" | "30m" | "1h" | "2h" | "4h" | "6h" | "8h" | "12h" | "1d";

// Times are UNIX seconds (UTC), as api.result_payload writes them.
export interface Point {
  time: number;
  value: number;
}

export interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

export type ExitReason = "exit_signal" | "stop_loss" | "take_profit" | "end_of_window";
// How a candle that reached both the stop and the take profit was decided (rule 19); null in
// runs from engines before 1.2.0.
export type LevelsResolution = "1m" | "same_minute" | null;

export interface Trade {
  entry_time: number;
  entry_price: number;
  exit_time: number;
  exit_price: number;
  return_pct: number;
  exit_reason: ExitReason;
  both_levels_hit?: boolean;
  levels_resolution?: LevelsResolution;
  resolution_minute?: number | null;
  stop_price?: number | null;
  take_profit_price?: number | null;
}

export interface DataGap {
  after: number;
  before: number;
  missing_candles: number;
}

export interface ResultMetrics extends Metrics {
  final_equity: number;
  stop_first_return_pct?: number | null;
}

export interface RunResult {
  data_gaps?: DataGap[];
  metrics: ResultMetrics;
  trades: Trade[];
  markers: { time: number; side: "buy" | "sell"; price: number }[];
  candles: Candle[];
  equity: Point[];
  indicators: Record<string, Point[]>;
}

// GET /api/runs/{id} (api._run_json): a history row plus the full result.
export interface Run extends RunSummary {
  data_sha256: string | null;
  result: RunResult | null;
}
