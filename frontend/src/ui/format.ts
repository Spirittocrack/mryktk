// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
/** 金额文本使用十进制字符串和整数舍入，不经过浮点金额运算。 */
export function formatDecimal(value?: string | null, digits = 2, signed = false, shift = 0): string {
  if (value == null || !/^-?\d+(\.\d+)?$/.test(value)) return '—';
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.');
  const scale = digits + shift;
  const kept = (fraction + '0'.repeat(scale)).slice(0, scale);
  let units = BigInt(whole + kept);
  if (Number(fraction[scale] ?? '0') >= 5) units += 1n;
  const str = units.toString().padStart(digits + 1, '0');
  const integer = (digits ? str.slice(0, -digits) : str).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  const suffix = digits ? `.${str.slice(-digits)}` : '';
  const sign = units === 0n ? '' : negative ? '−' : signed ? '+' : '';
  return `${sign}${integer}${suffix}`;
}

export const formatMoney = (value?: string | null) => formatDecimal(value);
export const formatPercent = (value?: string | null) =>
  value == null ? '—' : `${formatDecimal(value, 2, false, 2)}%`;
export const pnlClass = (value?: string | null) => !value || !/[1-9]/.test(value) ? '' : value.startsWith('-') ? 'pnl-negative' : 'pnl-positive';

function scaledDecimal(value?: string | null, scale = 4): bigint {
  if (value == null || !/^-?\d+(\.\d+)?$/.test(value)) return 0n;
  const negative = value.startsWith('-');
  const [whole, fraction = ''] = value.replace(/^-/, '').split('.');
  const units = BigInt(`${whole}${(fraction + '0'.repeat(scale)).slice(0, scale)}`);
  return negative ? -units : units;
}

function decimalFromScaled(value: bigint, scale = 4): string {
  const negative = value < 0n;
  const raw = (negative ? -value : value).toString().padStart(scale + 1, '0');
  return `${negative ? '-' : ''}${raw.slice(0, -scale)}.${raw.slice(-scale)}`;
}

export function sumDecimals(values: Array<string | null | undefined>): string {
  return decimalFromScaled(values.reduce((total, value) => total + scaledDecimal(value), 0n));
}

export function multiplyDecimal(value: string, multiplier: number): string {
  return decimalFromScaled(scaledDecimal(value) * BigInt(multiplier));
}

export function compareDecimals(left: string, right: string): number {
  const a = scaledDecimal(left);
  const b = scaledDecimal(right);
  return a === b ? 0 : a < b ? -1 : 1;
}

export function formatTime(value?: string | null): string {
  if (!value) return '暂无记录';
  // 后端无时区时间按交易所北京时间解释。
  const date = new Date(/Z$|[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}+08:00`);
  return Number.isNaN(date.getTime()) ? '暂无记录' : new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }).format(date);
}

const labels: Record<string, string> = {
  RUNNING: '运行中', PAUSED: '已暂停', NORMAL: '正常', SIM: '模拟盘', LIVE: '实盘',
  BUY: '买入', SELL: '卖出', CREATED: '待提交', SUBMITTED: '提交中', ACKED: '已受理',
  PARTIALLY_FILLED: '部分成交', FILLED: '全部成交', CANCELLED: '已撤销', REJECTED: '已拒绝', EXPIRED: '已过期',
  PRE_OPEN: '盘前准备', AUCTION_OPEN: '开盘竞价', PRE_CONT: '等待开盘',
  CONTINUOUS_AM: '上午交易', CONTINUOUS_PM: '下午交易', LUNCH: '午间休市',
  AUCTION_CLOSE: '收盘竞价', POST_CLOSE: '盘后处理', FINAL_RECON: '日终对账', MAINTENANCE: '休市维护',
  NEW_OPEN_HALTED: '暂停开仓', DRAWDOWN_WARN: '回撤预警', PASS: '通过', REJECT: '拒绝',
  APPROVED: '通过', trend_rs: '趋势与相对强弱', multi_factor: '多因子策略',
  approved: '通过', fill: '成交回报', SIGNAL_GENERATED: '生成信号', AI_ANALYZED: 'AI 分析', INTENT_BUILT: '生成交易意图',
  RISK_DECIDED: '风控决策', ORDER_SUBMITTED: '提交委托', TRADE_FILLED: '成交', LEDGER_UPDATED: '账本更新',
};
export const statusLabel = (value?: string | null) => {
  if (!value) return '待获取';
  if (value.startsWith('rejected:')) return `拒绝：${value.slice('rejected:'.length).trim()}`;
  return labels[value] ?? value;
};
