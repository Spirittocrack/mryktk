// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
// 与后端 app/schemas/responses.py 对齐的前端类型。金额均为字符串。

export interface StrategyInfo {
  name: string;
  display_name: string;
  version: string;
  summary: string;
  rules: string[];
  default?: string;
}

export interface StatusBar {
  account_mode: 'SIM' | 'LIVE';
  account_id: string;
  account_name: string;
  trading_cycle: 'T0' | 'T1';
  market_state: string;
  strategy_state: string;
  strategy: StrategyInfo;
  quote_update_time?: string | null;
  broker_connected: boolean;
  last_recon?: string | null;
  reconciliation?: { trade_date: string; unexplained_diff_count: number; status: 'CLEAN' | 'DIFF' } | null;
}

export interface OverviewMetrics {
  net_asset: string;
  available_cash: string;
  frozen_cash: string;
  position_value: string;
  daily_pnl: string;
  cumulative_return: string;
  max_drawdown: string;
  target_progress: string;
}

export interface Overview {
  status_bar: StatusBar;
  metrics: OverviewMetrics;
  quote_stale: boolean;
  cash_policy?: { state: 'SELL_ONLY' | 'CHECK_PER_ORDER'; minimum_buy_fees: string; reason: string };
}

export interface PositionItem {
  symbol: string;
  name?: string | null;
  total_qty: number;
  sellable_qty: number;
  frozen_qty: number;
  avg_cost: string;
  market_price: string;
  float_pnl: string;
  position_ratio: string;
  risk_state: string;
  security_type: string;
  trading_cycle: 'T0' | 'T1';
  quantity_unit: string;
}

export interface OrderItem {
  client_order_id: string;
  broker_order_id?: string | null;
  trace_id: string;
  symbol: string;
  name?: string | null;
  side: string;
  price: string;
  qty: number;
  filled_qty: number;
  status: string;
  filled_at?: string | null;
  security_type: string;
  trading_cycle: 'T0' | 'T1';
  quantity_unit: string;
}

export interface AIDecisionItem {
  trace_id: string;
  symbol: string;
  name?: string | null;
  basis: string;
  references: string[];
  generated_at?: string | null;
  strategy_version: string;
  model_version: string;
  prompt_version: string;
  valid_until?: string | null;
  risk_result: string;
  related_order?: string | null;
}

export interface RiskEventItem {
  trace_id: string;
  result: string;
  reject_reason?: string | null;
  checks: string[];
}

export interface RiskInfo {
  params: Record<string, unknown>;
  runtime_state: string;
  events: RiskEventItem[];
}

export interface SettingsInfo {
  datasources: { sources: Array<{ name: string; kind: string; priority: number; enabled: boolean }> };
  strategy: StrategyInfo;
  account: Record<string, unknown>;
  runtime_state: string;
}

// ---------- 自选股 / 个股详情 ----------

export interface SearchHitItem {
  symbol: string;
  name: string;
  market_label: string;
  security_type: string;
  trading_cycle: 'T0' | 'T1';
}

export interface SecuritySearchResp {
  items: SearchHitItem[];
}

export interface WatchlistQuoteItem {
  symbol: string;
  name?: string | null;
  note?: string | null;
  price?: string | null;
  prev_close?: string | null;
  change?: string | null;
  change_pct?: string | null;
  volume?: string | null;
  stale: boolean;
  security_type: string;
  trading_cycle: 'T0' | 'T1';
  quantity_unit: string;
}

export interface WatchlistResp {
  items: WatchlistQuoteItem[];
}

export interface KlineBar {
  ts: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
}

/** MACD 三要素（字符串保精度）。 */
export interface MacdValue {
  dif: string | null;
  dea: string | null;
  bar: string | null;
}

export interface KdjValue {
  k: string | null;
  d: string | null;
  j: string | null;
}

export interface BollValue {
  upper: string | null;
  mid: string | null;
  lower: string | null;
  width: string | null;
  percent_b: string | null;
}

/** 指标快照。数据不足的指标为 null。 */
export interface IndicatorSnapshot {
  ma5?: string | null;
  ma10?: string | null;
  ma20?: string | null;
  ma60?: string | null;
  ema12?: string | null;
  ema26?: string | null;
  macd?: MacdValue | null;
  rsi6?: string | null;
  rsi14?: string | null;
  kdj?: KdjValue | null;
  boll?: BollValue | null;
  atr14?: string | null;
  volume_ratio?: string | null;
  rs20?: string | null;
}

export type KlineFreq = '5m' | '15m' | '30m' | '60m' | '1d' | '1w' | '1M';

export interface SecurityDetail {
  symbol: string;
  name?: string | null;
  freq: string;
  price?: string | null;
  prev_close?: string | null;
  change_pct?: string | null;
  stale: boolean;
  bars: KlineBar[];
  indicators: IndicatorSnapshot;
  conviction?: string | null;
  conviction_reason: string;
  security_type: string;
  trading_cycle: 'T0' | 'T1';
  quantity_unit: string;
}
