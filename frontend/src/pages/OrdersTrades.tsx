// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button, Card, Empty, Progress, Space, Table, Tag, Timeline } from 'antd';
import { get } from '../api/client';
import type { OrderItem } from '../api/types';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import { formatMoney, formatTime, statusLabel } from '../ui/format';
import QueryFeedback from '../ui/QueryFeedback';
import StockIdentity from '../ui/StockIdentity';
import { useAccount } from '../account';

interface TimelineItem {
  stage: string;
  trace_id: string;
  ts?: string | null;
  detail: Record<string, unknown>;
}

export default function OrdersTrades() {
  const { account, params, path } = useAccount();
  const [expanded, setExpanded] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setPage(1); setExpanded([]); }, [account]);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['orders', account, page, pageSize],
    queryFn: () => get<{ items: OrderItem[]; page_meta: { page: number; size: number; total: number } }>('/orders', { ...params, page, size: pageSize }),
  });
  const items = data?.items ?? [];
  const total = data?.page_meta.total ?? 0;

  return (
    <div className="page-stack">
      <QueryFeedback error={isError} retry={refetch} cached={!!data} />
      <Card
        title="委托与成交"
        extra={<Space><span className="card-caption">共 {total} 条委托</span><Button href={`/api/v1${path('/orders/export')}`} target="_blank">导出 CSV</Button></Space>}
      >
        <Table
          rowKey="client_order_id"
          loading={isLoading}
          dataSource={items}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            pageSizeOptions: PAGE_SIZE_OPTIONS,
            showTotal: (count, range) => `第 ${range[0]}–${range[1]} 条 · 共 ${count} 条`,
            locale: { items_per_page: '条 / 页' },
            onChange: (nextPage, nextSize) => {
              setPage(nextSize !== pageSize ? 1 : nextPage);
              setPageSize(nextSize);
            },
          }}
          scroll={{ x: 1040 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无委托记录" /> }}
          columns={[
            { title: '标的', width: 180, fixed: 'left', render: (_: unknown, item: OrderItem) => <StockIdentity symbol={item.symbol} name={item.name} /> },
            { title: '方向', dataIndex: 'side', width: 90, render: (value: string) => <Tag bordered={false} color={value === 'BUY' ? 'red' : 'green'}>{statusLabel(value)}</Tag> },
            { title: '委托价', dataIndex: 'price', width: 120, render: (value: string) => formatMoney(value) },
            {
              title: '成交进度',
              width: 180,
              render: (_: unknown, item: OrderItem) => {
                const percent = item.qty > 0
                  ? Math.min(100, Math.max(0, item.filled_qty / item.qty * 100))
                  : 0;
                return (
                  <div className="fill-progress">
                    <span><strong>{item.filled_qty.toLocaleString('zh-CN')}</strong> / {item.qty.toLocaleString('zh-CN')} {item.quantity_unit}</span>
                    <Progress
                      percent={percent}
                      showInfo={false}
                      size="small"
                      status={item.status === 'REJECTED' ? 'exception' : undefined}
                      strokeColor={percent >= 100 ? '#248367' : percent > 0 ? '#0071e3' : '#c7c7cc'}
                    />
                  </div>
                );
              },
            },
            {
              title: '成交时间',
              dataIndex: 'filled_at',
              width: 160,
              render: (value?: string | null) => value ? formatTime(value) : <span className="secondary-text">—</span>,
            },
            {
              title: '状态',
              dataIndex: 'status',
              width: 110,
              render: (value: string) => {
                const color = value === 'FILLED' ? 'green'
                  : value === 'PARTIALLY_FILLED' ? 'gold'
                    : value === 'REJECTED' ? 'red'
                      : value === 'CANCELLED' || value === 'EXPIRED' ? 'default' : 'blue';
                return <Tag bordered={false} color={color}>{statusLabel(value)}</Tag>;
              },
            },
            { title: '委托编号', dataIndex: 'client_order_id', ellipsis: true, render: (value: string) => <span className="mono secondary-text">{value}</span> },
          ]}
          expandable={{
            expandedRowKeys: expanded,
            onExpandedRowsChange: keys => setExpanded(keys as string[]),
            expandedRowRender: record => <OrderTimeline coid={record.client_order_id} />,
          }}
        />
      </Card>
    </div>
  );
}

function OrderTimeline({ coid }: { coid: string }) {
  const { account, params } = useAccount();
  const { data, isLoading } = useQuery({
    queryKey: ['order-timeline', account, coid],
    queryFn: () => get<{ timeline: TimelineItem[] }>(`/orders/${coid}/timeline`, params),
  });
  if (isLoading) return <span className="secondary-text">正在读取交易时间线…</span>;
  const items = data?.timeline ?? [];
  return items.length ? (
    <Timeline items={items.map(item => ({
      children: <div><strong>{statusLabel(item.stage)}</strong>{item.ts && <span className="timeline-time">{formatTime(item.ts)}</span>}<pre className="timeline-detail">{JSON.stringify(item.detail, null, 2)}</pre></div>,
    }))} />
  ) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无更多时间线记录" />;
}
