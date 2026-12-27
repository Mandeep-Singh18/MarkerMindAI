export interface ProductSpec {
  exchange: string;
  exchange_product_id: number;
  symbol: string;
  contract_type: string;
  state: string;
  description: string | null;
  underlying_asset: string | null;
  quoting_asset: string | null;
  settling_asset: string | null;
  contract_value: number;
  tick_size: number;
  initial_margin_pct: number;
  maintenance_margin_pct: number;
  max_leverage: number;
  max_leverage_notional: number | null;
  taker_fee_rate: number;
  maker_fee_rate: number;
  funding_method: string | null;
  position_size_limit: number | null;
  supported_leverage_scenarios: number[];
  default_paper_leverage: number;
}

export interface TickerSnapshot {
  exchange: string;
  symbol: string;
  last_price: number | null;
  mark_price: number | null;
  spot_price: number | null;
  best_bid: number | null;
  best_ask: number | null;
  spread: number | null;
  spread_bps: number | null;
  open_24h: number | null;
  high_24h: number | null;
  low_24h: number | null;
  volume_24h: number | null;
  turnover_usd_24h: number | null;
  open_interest: number | null;
  open_interest_usd: number | null;
  funding_rate: number | null;
  basis: number | null;
  basis_bps: number | null;
  exchange_timestamp_utc: string;
  source: string;
}

export interface Candle {
  exchange: string;
  symbol: string;
  timeframe: string;
  timestamp_utc: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  source: string;
}

export interface DatasetHealth {
  exchange: string;
  symbol: string;
  timeframe: string;
  candle_count: number;
  first_timestamp_utc: string | null;
  last_timestamp_utc: string | null;
  staleness_seconds: number | null;
  last_validation_valid: boolean | null;
  last_validation_missing: number | null;
  last_validation_rejected: number | null;
  last_validation_duplicates: number | null;
}

export interface DataHealthResponse {
  status: string;
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  exchange: {
    exchange: string;
    environment: string;
    status: string;
    base_url: string;
    latency_ms: number | null;
    checked_at_utc: string;
    message: string | null;
  };
  products_cached: number;
  tracked_symbols: string[];
  supported_timeframes: string[];
  active_timeframes: string[];
  datasets: DatasetHealth[];
  checked_at_utc: string;
}

export interface InstrumentOverview {
  symbol: string;
  product: ProductSpec | null;
  ticker: TickerSnapshot | null;
  ticker_error: string | null;
  candles: Candle[];
}

export interface OverviewResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  default_paper_leverage: number;
  leverage_research_scenarios: number[];
  virtual_account_balance_inr: number;
  timeframe: string;
  instruments: InstrumentOverview[];
  data_health: DataHealthResponse;
}

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/$/, "") ??
  "http://127.0.0.1:8000";

export async function fetchOverview(
  timeframe: string = "1h",
  candleLimit: number = 120
): Promise<OverviewResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/overview?timeframe=${encodeURIComponent(timeframe)}&candle_limit=${candleLimit}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Backend responded with HTTP ${res.status}`);
  }
  return res.json();
}

export async function triggerSync(
  timeframe: string = "1h",
  lookbackCandles: number = 200
): Promise<void> {
  const res = await fetch(
    `${API_BASE}/api/v1/sync?timeframe=${encodeURIComponent(timeframe)}&lookback_candles=${lookbackCandles}&incremental=true`,
    { method: "POST" }
  );
  if (!res.ok) {
    throw new Error(`Sync failed with HTTP ${res.status}`);
  }
}

export interface BenchmarkPair {
  pair_group: string;
  primary_instrument_id: string;
  secondary_instrument_id: string;
  available: boolean;
  unavailable_reason: string | null;
  asset_classification: string;
  warning_tags: string[];
  note: string | null;
  delta_mark_price: string | null;
  delta_spread_bps: string | null;
  binance_mark_price: string | null;
  binance_index_price: string | null;
  binance_spread_bps: string | null;
  price_diff_usd_vs_usdt: string | null;
  basis_pct: string | null;
  basis_bps: string | null;
  delta_funding_rate_8h: string | null;
  delta_funding_annualized_pct: string | null;
  binance_funding_rate_8h: string | null;
  binance_funding_annualized_pct: string | null;
  funding_diff_annualized_pct: string | null;
  open_interest_ratio_delta_to_binance: string | null;
  overlapping_candle_count: number;
  close_price_correlation: number | null;
  correlation_timeframe: string | null;
  timestamp_skew_seconds: string | null;
  skew_exceeds_threshold: boolean;
  delta_stale: boolean;
  binance_stale: boolean;
  flags: string[];
}

export interface BenchmarkOverviewResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  data_separation_policy: string;
  gold_basis_warning: string;
  gold_basis_explanation: string;
  binance_listed_symbols: string[];
  binance_unavailable_symbols: string[];
  comparisons: BenchmarkPair[];
  checked_at_utc: string;
}

export interface BenchmarkHealthResponse {
  status: string;
  exchanges: {
    delta_india: { status: string; latency_ms: number | null; base_url: string };
    binance_usdm: { status: string; latency_ms: number | null; base_url: string };
  };
  binance_listed_symbols: string[];
  binance_unavailable_symbols: string[];
  checked_at_utc: string;
}

export async function fetchBenchmarkOverview(
  timeframe: string = "1h"
): Promise<BenchmarkOverviewResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/benchmark/overview?timeframe=${encodeURIComponent(timeframe)}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Benchmark API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export async function fetchBenchmarkHealth(): Promise<BenchmarkHealthResponse> {
  const res = await fetch(`${API_BASE}/api/v1/benchmark/health`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Benchmark health API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export interface LiveInstrumentState {
  exchange: string;
  instrument_id: string;
  symbol: string;
  product_id: number | null;
  last_price: string | null;
  mark_price: string | null;
  index_price: string | null;
  best_bid: string | null;
  best_ask: string | null;
  spread: string | null;
  spread_bps: string | null;
  mark_index_basis: string | null;
  mark_index_basis_bps: string | null;
  funding_rate_pct_raw: string | null;
  funding_rate_8h_fraction: string | null;
  open_interest: string | null;
  last_update_utc: string | null;
  age_seconds: number | null;
  source: "ws" | "rest_fallback";
  status: "LIVE" | "STALE" | "DISCONNECTED";
  ws_messages_count: number;
}

export interface LiveSnapshotResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  exchange: string;
  status: "LIVE" | "STALE" | "DISCONNECTED";
  generated_at_utc: string;
  ws_health: {
    ws_url: string;
    connected: boolean;
    uptime_seconds: number;
    reconnect_count: number;
    messages_total: number;
    messages_per_second: number;
    last_message_utc: string | null;
    last_error: string | null;
    accepted_channels: string[];
    rest_fallback_active: boolean;
  };
  instruments: Record<string, LiveInstrumentState>;
}

export function getLiveWebSocketUrl(): string {
  const wsBase = API_BASE.replace(/^http:/, "ws:").replace(/^https:/, "wss:");
  return `${wsBase}/api/v1/live/stream`;
}

export async function fetchLiveSnapshot(): Promise<LiveSnapshotResponse> {
  const res = await fetch(`${API_BASE}/api/v1/live/snapshot`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Live snapshot API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export interface RegimeEntry {
  exchange: string;
  symbol: string;
  timeframe: string;
  bar_count: number;
  regime: string;
  confidence: number;
  ema_alignment: string;
  evidence: string[];
  opposing_evidence: string[];
  feed_stale?: boolean;
  latest_features: {
    rsi_14: number | null;
    adx_14: number | null;
    atr_pct: number | null;
    bb_width_pct: number | null;
    vol_percentile: number | null;
    vwap_utc: number | null;
    bos: string | null;
    choch: string | null;
    structure_label: string | null;
    insufficient_history: boolean;
  } | null;
}

export interface AnalysisOverviewResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  exchange: string;
  timeframes: string[];
  no_look_ahead_guarantee: boolean;
  instruments: Record<string, RegimeEntry[]>;
  generated_at_utc: string;
}

export async function fetchAnalysisOverview(): Promise<AnalysisOverviewResponse> {
  const res = await fetch(`${API_BASE}/api/v1/analysis/overview`, {
    cache: "no-store",
  });
  if (!res.ok) {
    throw new Error(`Analysis overview API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export interface SignalCandidate {
  action: "LONG" | "SHORT" | "WATCH" | "NO_TRADE";
  symbol: string;
  timeframe: string;
  higher_timeframe: string | null;
  strategy_id: string;
  strategy_version: string;
  regime: string;
  experimental?: boolean;
  entry_price: string | null;
  entry_zone: string[];
  stop_loss: string | null;
  targets: string[];
  reward_risk_ratio: string | null;
  confidence: number;
  evidence: string[];
  opposing_evidence: string[];
  invalidation_reason: string | null;
  explanation: string;
  rejected_strategies: { strategy_id: string; reason: string }[];
  candle_timestamp_utc: string | null;
  generated_at_utc: string;
}

export interface SignalScanResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  scanned_at_utc: string;
  count: number;
  signals: SignalCandidate[];
}

export async function fetchSignalScan(
  symbols = "BTCUSD,XAUTUSD",
  timeframes = "15m,1h"
): Promise<SignalScanResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/signals/scan?symbols=${encodeURIComponent(symbols)}&timeframes=${encodeURIComponent(timeframes)}`,
    { cache: "no-store" }
  );
  if (!res.ok) {
    throw new Error(`Signal scan API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export interface BacktestRunItem {
  id: number;
  record_type: string;
  symbol: string;
  timeframe: string;
  strategy_id: string;
  leverage: number;
  sizing_mode: string;
  supported_leverage: boolean;
  net_pnl_inr: string;
  net_pnl_pct: string;
  trades_count: number;
  rejections_count: number;
  liquidations_count: number;
  max_drawdown_pct: string;
  win_rate_pct: string;
  profit_factor: string | null;
  sharpe_ratio: string | null;
  metrics: {
    status?: string;
    ruin_prob_50pct?: number;
    ruin_prob_80pct?: number;
    liquidation_freq_pct?: number;
  };
  created_at_utc: string;
}

export interface RiskRejectionItem {
  id: number;
  symbol: string;
  side: string;
  approved: boolean;
  leverage: number;
  sizing_mode: string;
  stop_loss_distance_pct: string;
  liquidation_distance_pct: string | null;
  est_fees_gst_inr: string;
  rejection_reasons: string[];
  decided_at_utc: string;
}

export async function fetchBacktestRuns(): Promise<{ count: number; runs: BacktestRunItem[] }> {
  const res = await fetch(`${API_BASE}/api/v1/backtest/runs?limit=30`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Backtest runs API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export async function fetchRiskRejections(): Promise<{ count: number; records: RiskRejectionItem[] }> {
  const res = await fetch(`${API_BASE}/api/v1/risk/rejections?limit=15`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Risk rejections API responded with HTTP ${res.status}`);
  }
  return res.json();
}

export interface PaperStatusResponse {
  paper_trading_only: boolean;
  real_order_placement_enabled: boolean;
  ledger: string;
  engine_state: string;
  active_leverage: number;
  equity_inr: string;
  unrealized_pnl_inr: string;
  margin_used_inr: string;
  available_margin_inr: string;
  open_risk_pct: string;
  daily_loss_pct: string;
  consecutive_losses: number;
  paused_by_loss_streak: boolean;
  open_positions_count: number;
  pending_orders_count: number;
  closed_trades_count: number;
  feed_status: string;
}

export interface PaperPositionItem {
  position_id: string;
  symbol: string;
  side: string;
  leverage: number;
  notional_inr: string;
  entry_price: string;
  mark_price: string | null;
  unrealized_pnl_inr: string | null;
  stop_loss_distance_pct: string;
  liquidation_distance_pct: string;
}

export interface PaperTradeItem {
  trade_id: string;
  symbol: string;
  side: string;
  leverage: number;
  exit_reason: string;
  fees_gst_inr: string;
  funding_inr: string;
  net_pnl_inr: string;
  closed_at_utc: string;
}

export async function fetchPaperStatus(): Promise<PaperStatusResponse> {
  const res = await fetch(`${API_BASE}/api/v1/paper/status`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Paper status HTTP ${res.status}`);
  return res.json();
}

export async function fetchPaperPositions(): Promise<{ count: number; positions: PaperPositionItem[] }> {
  const res = await fetch(`${API_BASE}/api/v1/paper/positions`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Paper positions HTTP ${res.status}`);
  return res.json();
}

export async function fetchPaperTrades(): Promise<{ count: number; trades: PaperTradeItem[] }> {
  const res = await fetch(`${API_BASE}/api/v1/paper/trades?limit=20`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Paper trades HTTP ${res.status}`);
  return res.json();
}

export interface MentorExplanationPoint {
  id: number;
  question: string;
  answer: string;
}

export interface MentorReportResponse {
  session_id: string;
  mode: string;
  symbol: string;
  timeframe: string;
  revealed: boolean;
  system_action: string;
  prompt?: string;
  explanation_points: MentorExplanationPoint[];
  evidence_json: Record<string, unknown> | null;
}

export interface MentorProgressResponse {
  think_first_total: number;
  think_first_aligned: number;
  accuracy_vs_system_pct: number;
  current_alignment_streak: number;
  independent_ideas_total: number;
  independent_ideas_approved: number;
  recurring_mistakes: { tag: string; count: number }[];
}

export async function fetchMentorReport(
  symbol = "BTCUSD",
  timeframe = "1h",
  mode = "learn"
): Promise<MentorReportResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/mentor/report?symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&mode=${encodeURIComponent(mode)}`,
    { cache: "no-store" }
  );
  if (!res.ok) throw new Error(`Mentor report HTTP ${res.status}`);
  return res.json();
}

export async function fetchMentorProgress(): Promise<MentorProgressResponse> {
  const res = await fetch(`${API_BASE}/api/v1/mentor/progress`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Mentor progress HTTP ${res.status}`);
  return res.json();
}

export interface MLModelSummary {
  model_id: string;
  model_name: string;
  version: string;
  symbol: string;
  timeframe: string;
  role: "Champion" | "Challenger";
  is_champion: boolean;
  created_at_utc: string;
  training_utc_window?: { start: string; end: string };
  feature_importance?: Record<string, number>;
  metrics?: {
    brier_score?: number;
    profit_factor?: number | null;
    expectancy_r?: number;
    max_drawdown_pct?: number;
    trade_count?: number;
    minimum_trades_required?: number;
    sample_size_warning?: boolean;
    out_of_sample_validated?: boolean;
  };
}

export interface MLDriftResponse {
  status: "OK" | "DRIFT_WARNING" | "INSUFFICIENT_SAMPLE";
  feature_drift?: { status: string };
  calibration_drift?: { status: string; sample_count?: number; brier_score?: number | null };
  alerts?: { alert_type: string; severity: string; created_at_utc: string }[];
  message?: string;
}

export async function fetchMLModels(): Promise<{ models: MLModelSummary[] }> {
  const res = await fetch(`${API_BASE}/api/v1/ml/models`, { cache: "no-store" });
  if (!res.ok) throw new Error(`ML models API HTTP ${res.status}`);
  return res.json();
}

export async function fetchMLDrift(): Promise<MLDriftResponse> {
  const res = await fetch(`${API_BASE}/api/v1/ml/drift`, { cache: "no-store" });
  if (!res.ok) throw new Error(`ML drift API HTTP ${res.status}`);
  return res.json();
}

export async function promoteMLModel(modelId: string): Promise<{
  verdict: string;
  reasons: { check: string; passed: boolean; observed: unknown; required: unknown; message: string }[];
}> {
  const res = await fetch(`${API_BASE}/api/v1/ml/promote/${encodeURIComponent(modelId)}`, {
    method: "POST",
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ?? `ML promotion API HTTP ${res.status}`);
  }
  return res.json();
}

export interface ScalpingMetricSummary {
  net_pnl_inr?: string;
  net_pnl_pct?: number;
  trade_count?: number;
  total_fees_gst_inr?: string;
  fee_gst_drag_pct_of_gross_profit?: number | null;
  liquidation_frequency_pct?: number;
  max_drawdown_pct?: number;
  edge_after_costs?: string;
  sample_size_warning?: boolean;
}

export interface ScalpingModeResult {
  status: string;
  supported_leverage: boolean;
  verdict: string;
  metrics: ScalpingMetricSummary;
}

export interface ScalpingComparison {
  leverage: number;
  status: string;
  maker_first: ScalpingModeResult | null;
  taker_only: ScalpingModeResult | null;
  hybrid: ScalpingModeResult | null;
}

export interface ScalpingCompareResponse {
  namespace: "scalping";
  symbol: string;
  run_id: string | null;
  fidelity: "TAPE_L2_REPLAY" | "LOW_FIDELITY_CANDLE_PROXY" | null;
  small_sample_warning: boolean;
  strategy_id: string;
  sizing_mode: "risk_sized" | "fixed_margin_test";
  comparisons: ScalpingComparison[];
  paper_trading_only: true;
  real_order_placement_enabled: false;
}

export interface ScalpingRunItem {
  run_id: string;
  symbol: string;
  timeframe: "1m";
  fidelity: "TAPE_L2_REPLAY" | "LOW_FIDELITY_CANDLE_PROXY";
  small_sample_warning: boolean;
  evaluation_count: number;
  trade_count: number;
  started_at_utc: string;
  completed_at_utc: string;
}

export interface ScalpingRunRequest {
  symbol: "BTCUSD" | "XAUTUSD";
  starting_equity_inr?: string;
  spread_bps?: string;
  latency_ms?: number;
  slippage_bps?: string;
  order_expiry_bars?: number;
}

export async function fetchScalpingRuns(): Promise<{
  namespace: "scalping";
  count: number;
  runs: ScalpingRunItem[];
}> {
  const res = await fetch(`${API_BASE}/api/v1/scalping/runs?limit=20`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Scalping runs API HTTP ${res.status}`);
  return res.json();
}

export async function fetchScalpingCompare(
  symbol: string,
  sizingMode: "risk_sized" | "fixed_margin_test",
  strategyId: string
): Promise<ScalpingCompareResponse> {
  const params = new URLSearchParams({
    symbol,
    sizing_mode: sizingMode,
    strategy_id: strategyId,
  });
  const res = await fetch(`${API_BASE}/api/v1/scalping/compare?${params}`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Scalping comparison API HTTP ${res.status}`);
  return res.json();
}

export async function runScalpingExperiment(
  options: ScalpingRunRequest
): Promise<{ run_id: string; evaluation_count: number; fidelity: string }> {
  const res = await fetch(`${API_BASE}/api/v1/scalping/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(options),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    throw new Error(body?.detail ?? `Scalping run API HTTP ${res.status}`);
  }
  return res.json();
}

export interface AdvancedStrategyEvaluation {
  strategy_id: string;
  strategy_name: string;
  strategy_version: string;
  strategy_type: "CORE" | "EXPERIMENTAL";
  symbol: string;
  timeframe: string;
  sample_size_warning: boolean;
  warnings: string[];
  verdict: string;
  metrics: {
    net_pnl_inr: string | null;
    profit_factor: number | null;
    max_drawdown_pct: number | null;
    trades_count: number;
    average_r: number | null;
  };
}

export interface AdvancedStrategyReport {
  status: string;
  generated_at_utc?: string;
  evaluation_design?: {
    minimum_trade_count?: number;
    chronological_split?: string;
  };
  evaluations: AdvancedStrategyEvaluation[];
  strategy_summary: {
    strategy_id: string;
    trade_count: number;
    verdict: string;
  }[];
  message?: string;
}

export interface SystemAuditReport {
  overall_status?: string;
  checked_at_utc?: string;
  checks: {
    name: string;
    status: string;
    severity: string;
  }[];
  message?: string;
}

export async function fetchAdvancedStrategyReport(): Promise<AdvancedStrategyReport> {
  const res = await fetch(`${API_BASE}/api/v1/research/advanced-strategies`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Advanced strategy API HTTP ${res.status}`);
  return res.json();
}

export async function fetchSystemAuditReport(): Promise<SystemAuditReport> {
  const res = await fetch(`${API_BASE}/api/v1/system/audit`, { cache: "no-store" });
  if (!res.ok) throw new Error(`System audit API HTTP ${res.status}`);
  return res.json();
}
