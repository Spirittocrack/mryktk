// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { Alert, Card, Empty, Progress, Skeleton, Table, Tag, Tooltip } from 'antd';
import { get } from '../api/client';
import type { Overview, PositionItem } from '../api/types';
import { formatDecimal, formatMoney, formatPercent, formatTime, pnlClass, statusLabel } from '../ui/format';
import QueryFeedback from '../ui/QueryFeedback';
import Icon from '../ui/Icon';
import StockIdentity from '../ui/StockIdentity';
import { useAccount } from '../account';

export default function OverviewPage() {
  const { account, params } = useAccount();
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ['overview', account], queryFn: () => get<Overview>('/overview', params) });
  const positions = useQuery({ queryKey: ['positions', account], queryFn: () => get<{ items: PositionItem[] }>('/positions', params) });
  const m = data?.metrics;
  const sb = data?.status_bar;
  const sellOnly = data?.cash_policy?.state === 'SELL_ONLY';
  // 浮点数仅用于图形比例；所有金额文字仍由十进制字符串格式化。
  const parts = [
    { name: '持仓市值', value: m?.position_value, color: '#0071e3' },
    { name: '可用现金', value: m?.available_cash, color: '#46a997' },
    { name: '冻结资金', value: m?.frozen_cash, color: '#a6b4cb' },
  ];
  const total = parts.reduce((sum, p) => sum + Math.max(0, Number(p.value ?? 0)), 0);
  const progress = Math.min(100, Math.max(0, Number(m?.target_progress ?? 0) * 100));

  return <div className="page-stack">
    <QueryFeedback error={isError} retry={refetch} cached={!!data} />
    <div className="status-strip">
      <span><i className={`status-dot ${isError || !data ? 'neutral' : ''}`} />{statusLabel(sb?.market_state)}</span>
      <span>账户 <strong>{sb?.account_name ?? (account === 'T0' ? 'T+0 账户' : 'T+1 账户')}</strong></span>
      <span>策略状态 <strong>{statusLabel(sb?.strategy_state)}</strong></span>
      <Tooltip title="此时间来自最近成交记录，不代表行情的实时更新时间。"><span>最近成交 <strong>{formatTime(sb?.quote_update_time)}</strong></span></Tooltip>
      <Tooltip title={sb?.reconciliation ? `未解释差异 ${sb.reconciliation.unexplained_diff_count} 项` : "盘后完成首次对账后展示"}>
        <span>最近对账 <strong className={sb?.reconciliation?.status === "DIFF" ? "pnl-negative" : undefined}>
          {sb?.reconciliation ? `${sb.reconciliation.trade_date} · ${sb.reconciliation.status === "CLEAN" ? "无差异" : "有差异"}` : "暂无记录"}
        </strong></span>
      </Tooltip>
      <span className="status-strip-end">每 5 秒同步页面数据</span>
    </div>
    {data?.cash_policy && <Alert className="cash-policy" type={sellOnly ? 'warning' : 'info'} showIcon
      message={sellOnly ? '现金不足 · 仅处理卖出信号' : '现金保护已开启 · 买入前逐笔校验'}
      description={<>{data.cash_policy.reason} 冻结资金不计入可用额度。资金恢复后将在下一决策周期重新检查。</>}
      action={<Link to="/risk">查看风控 <Icon name="arrow" size={14} /></Link>} />}
    {!isLoading && data && !data.cash_policy && <Alert type="info" showIcon message="现金保护状态暂未提供" description="当前服务未返回现金保护信息，请确认后端版本。" />}
    {isLoading && !data ? <Card><Skeleton active paragraph={{ rows: 4 }} /></Card> : <>
      <div className="asset-grid">
        <Card className="asset-card asset-primary"><div className="metric-label">账户净资产 <span>人民币</span></div>
          <Tooltip title={m ? `精确金额：${m.net_asset} 元` : undefined}><div className="asset-value"><span className="currency">¥</span>{formatMoney(m?.net_asset)}</div></Tooltip>
          <div className="asset-foot">可用现金 + 冻结资金 + 持仓市值</div></Card>
        <Card className="asset-card"><div className="metric-label">可用现金 {sellOnly && <Tag color="orange">买入暂停</Tag>}</div>
          <Tooltip title={m ? `精确金额：${m.available_cash} 元` : undefined}><div className="asset-value"><span className="currency">¥</span>{formatMoney(m?.available_cash)}</div></Tooltip>
          <div className="asset-foot">{m?.available_cash && /^0\.0[0-9]*[1-9]/.test(m.available_cash) && formatMoney(m.available_cash) === '0.00' ? '余额不足 0.01 元 · ' : ''}已扣除在途委托冻结金额</div></Card>
        <Card className="asset-card"><div className="metric-label">持仓市值 <Link to="/positions" aria-label="查看全部持仓"><Icon name="arrow" /></Link></div>
          <Tooltip title={m ? `精确金额：${m.position_value} 元` : undefined}><div className="asset-value"><span className="currency">¥</span>{formatMoney(m?.position_value)}</div></Tooltip>
          <div className="asset-foot">按账本最近可用价格估值</div></Card>
      </div>
      <Card className="secondary-metrics"><div className="secondary-grid">
        <div><span className="metric-label">累计收益</span><strong className={pnlClass(m?.cumulative_return)}>{formatDecimal(m?.cumulative_return, 2, true)}<small> 元</small></strong><span className="metric-caption">不含追加本金</span></div>
        <div><Tooltip title="当前后端以持仓浮盈亏近似当日盈亏，此处按真实计算口径命名。"><span className="metric-label">持仓浮盈亏</span></Tooltip><strong className={pnlClass(m?.daily_pnl)}>{formatDecimal(m?.daily_pnl, 2, true)}<small> 元</small></strong><span className="metric-caption">非严格当日收益口径</span></div>
        <div><span className="metric-label">冻结资金</span><strong>{formatMoney(m?.frozen_cash)}<small> 元</small></strong><span className="metric-caption">在途委托本金与预估费用</span></div>
        <div><span className="metric-label">最大回撤</span><strong className="muted">—</strong><span className="metric-caption">历史净值接入后计算</span></div>
      </div></Card>
    </>}
    <div className="overview-detail-grid">
      <Card title="资产分布" extra={<span className="card-caption">当前账本快照</span>}>
        <div className="allocation-bar" role="img" aria-label={parts.map(p => `${p.name} ${formatMoney(p.value)} 元`).join('，')}>
          {total > 0 && parts.map(p => <span key={p.name} style={{ width: `${Math.max(0, Number(p.value ?? 0)) / total * 100}%`, background: p.color }} />)}
        </div>
        <div className="allocation-legend">{parts.map(p => <div key={p.name}><span><i style={{ background: p.color }} />{p.name}</span><strong>{formatMoney(p.value)}<small> 元</small></strong></div>)}</div>
        <div className="target-block"><div><span>100 万元资产目标</span><strong>{formatPercent(m?.target_progress)}</strong></div>
          <Progress percent={progress} showInfo={false} strokeColor="#0071e3" size="small" />
          <span className="metric-caption">仅记录目标进度，不代表收益承诺。</span></div>
      </Card>
      <Card title="净值表现" extra={<Tag bordered={false}>待积累</Tag>}>
        <div className="chart-empty"><span className="empty-chart-icon"><Icon name="backtest" size={28} /></span>
          <h3>净值曲线尚未接入</h3><p>历史净值与基准数据准备好后，将在这里展示。<br />当前账户金额可在上方查看。</p>
          <Link to="/backtest">查看策略回测 <Icon name="arrow" size={14} /></Link>
        </div>
      </Card>
    </div>
    <Card title={`${account === 'T0' ? 'T+0' : 'T+1'} 持仓一览`} extra={<Link to="/positions">查看全部 <Icon name="arrow" size={14} /></Link>}>
      <QueryFeedback error={positions.isError} retry={positions.refetch} cached={!!positions.data} />
      <Table rowKey="symbol" size="middle" loading={positions.isLoading} pagination={false} scroll={{ x: 620 }}
        dataSource={positions.data?.items.filter(p => p.total_qty > 0).slice(0, 5) ?? []}
        locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无持仓，策略成交后将在这里展示" /> }}
        columns={[
          { title: '标的', render: (_: unknown, p: PositionItem) => <StockIdentity symbol={p.symbol} name={p.name} /> },
          { title: '持有 / 可卖', render: (_: unknown, p: PositionItem) => `${p.total_qty} / ${p.sellable_qty} ${p.quantity_unit}` },
          { title: '参考价格', dataIndex: 'market_price', render: formatMoney },
          { title: '浮盈亏（元）', dataIndex: 'float_pnl', render: (v: string) => <span className={pnlClass(v)}>{formatDecimal(v, 2, true)}</span> },
          { title: '仓位占比', dataIndex: 'position_ratio', render: formatPercent },
        ]} />
    </Card>
  </div>;
}
