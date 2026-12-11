// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Card, Empty, Progress, Table, Tag, Tooltip } from 'antd';
import { get } from '../api/client';
import type { PositionItem } from '../api/types';
import {
  compareDecimals,
  formatDecimal,
  formatMoney,
  formatPercent,
  multiplyDecimal,
  pnlClass,
  statusLabel,
  sumDecimals,
} from '../ui/format';
import QueryFeedback from '../ui/QueryFeedback';
import StockIdentity from '../ui/StockIdentity';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import { useAccount } from '../account';

export default function Positions() {
  const { account, params } = useAccount();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setPage(1); }, [account]);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['positions', account],
    queryFn: () => get<{ items: PositionItem[] }>('/positions', params),
  });
  const items = (data?.items ?? []).filter(item => item.total_qty > 0);
  const summary = useMemo(() => ({
    marketValue: sumDecimals(items.map(item => multiplyDecimal(item.market_price, item.total_qty))),
    floatPnl: sumDecimals(items.map(item => item.float_pnl)),
    sellable: items.reduce((total, item) => total + item.sellable_qty, 0),
    frozen: items.reduce((total, item) => total + item.frozen_qty, 0),
  }), [items]);

  return (
    <div className="page-stack">
      <QueryFeedback error={isError} retry={refetch} cached={!!data} />
      <div className="position-summary">
        <Card>
          <span className="metric-label">持仓标的</span>
          <strong>{items.length}<small> 只</small></strong>
          <span className="metric-caption">当前账本中的有效持仓</span>
        </Card>
        <Card>
          <span className="metric-label">持仓市值</span>
          <strong>¥{formatMoney(summary.marketValue)}</strong>
          <span className="metric-caption">按最近可用价格估值</span>
        </Card>
        <Card>
          <span className="metric-label">持仓浮盈亏</span>
          <strong className={pnlClass(summary.floatPnl)}>
            {formatDecimal(summary.floatPnl, 2, true)}<small> 元</small>
          </strong>
          <span className="metric-caption">未实现收益</span>
        </Card>
        <Card>
          <span className="metric-label">可卖数量</span>
          <strong>{summary.sellable.toLocaleString('zh-CN')}<small> 单位</small></strong>
          <span className="metric-caption">冻结 {summary.frozen.toLocaleString('zh-CN')} 单位</span>
        </Card>
      </div>

      <Card title="持仓明细" extra={<span className="card-caption">共 {items.length} 个标的 · {account === 'T0' ? '当日可回转' : '次日可卖'}口径</span>}>
        <Table
          rowKey="symbol"
          loading={isLoading}
          dataSource={items}
          pagination={{
            current: page,
            pageSize,
            total: items.length,
            showSizeChanger: true,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            showTotal: (total, range) => `第 ${range[0]}–${range[1]} 条 · 共 ${total} 条`,
            locale: { items_per_page: '条 / 页' },
            onChange: (nextPage, nextSize) => {
              setPage(nextSize !== pageSize ? 1 : nextPage);
              setPageSize(nextSize);
            },
          }}
          scroll={{ x: 920 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无持仓，策略成交后将在这里展示" /> }}
          columns={[
            {
              title: '标的',
              width: 180,
              fixed: 'left',
              render: (_: unknown, item: PositionItem) => <StockIdentity symbol={item.symbol} name={item.name} />,
            },
            {
              title: '持有 / 可卖',
              width: 130,
              render: (_: unknown, item: PositionItem) => (
                <span className="quantity-cell">
                  <strong>{item.total_qty.toLocaleString('zh-CN')}</strong>
                  <small>{item.sellable_qty.toLocaleString('zh-CN')} {item.quantity_unit}可卖</small>
                </span>
              ),
            },
            {
              title: '成本 / 现价',
              width: 150,
              render: (_: unknown, item: PositionItem) => (
                <span className="price-pair">
                  <strong>{formatMoney(item.market_price)}</strong>
                  <small>成本 {formatMoney(item.avg_cost)}</small>
                </span>
              ),
            },
            {
              title: '浮盈亏',
              width: 140,
              sorter: (a, b) => compareDecimals(a.float_pnl, b.float_pnl),
              render: (_: unknown, item: PositionItem) => (
                <span className={`pnl-cell ${pnlClass(item.float_pnl)}`}>
                  <strong>{formatDecimal(item.float_pnl, 2, true)}</strong><small>元</small>
                </span>
              ),
            },
            {
              title: '仓位占比',
              width: 170,
              sorter: (a, b) => compareDecimals(a.position_ratio, b.position_ratio),
              render: (_: unknown, item: PositionItem) => (
                <div className="position-ratio">
                  <span>{formatPercent(item.position_ratio)}</span>
                  <Progress percent={Math.min(100, Number(item.position_ratio) * 100)} showInfo={false} size="small" strokeColor="#6f9ecf" />
                </div>
              ),
            },
            {
              title: '冻结',
              dataIndex: 'frozen_qty',
              width: 90,
              render: (value: number, item: PositionItem) => value > 0
                ? <Tooltip title="存在冻结持仓"><Tag color="orange">{value} {item.quantity_unit}</Tag></Tooltip>
                : <span className="muted">—</span>,
            },
            {
              title: '风险状态',
              dataIndex: 'risk_state',
              width: 110,
              render: (value: string) => <Tag bordered={false} color={value === 'NORMAL' ? 'green' : 'orange'}>{statusLabel(value)}</Tag>,
            },
          ]}
        />
      </Card>
      <div className="table-footnote">价格与浮盈亏来自账本最近一次估值；行情过期时请以顶部状态提示为准。</div>
    </div>
  );
}
