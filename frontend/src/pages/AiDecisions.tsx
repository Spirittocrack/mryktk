// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Card, Empty, Table, Tag } from 'antd';
import { get } from '../api/client';
import type { AIDecisionItem } from '../api/types';
import { formatTime, statusLabel } from '../ui/format';
import QueryFeedback from '../ui/QueryFeedback';
import StockIdentity from '../ui/StockIdentity';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import { useAccount } from '../account';

export default function AiDecisions() {
  const { account, params } = useAccount();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setPage(1); }, [account]);
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['ai-decisions', account],
    queryFn: () => get<{ items: AIDecisionItem[] }>('/ai-decisions', params),
  });
  const items = data?.items ?? [];

  return (
    <div className="page-stack">
      <QueryFeedback error={isError} retry={refetch} cached={!!data} />
      <Card
        title="AI 决策记录"
        extra={<span className="card-caption">AI 只提供建议，最终由独立风控裁决</span>}
      >
        <Table
          rowKey="trace_id"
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
          scroll={{ x: 980 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无 AI 决策记录" /> }}
          columns={[
            {
              title: '标的',
              width: 180,
              fixed: 'left',
              render: (_: unknown, item: AIDecisionItem) => <StockIdentity symbol={item.symbol} name={item.name} />,
            },
            {
              title: '信号依据',
              dataIndex: 'basis',
              ellipsis: true,
              render: (value: string) => value || <span className="muted">暂无说明</span>,
            },
            { title: '生成时间', dataIndex: 'generated_at', width: 145, render: formatTime },
            { title: '策略版本', dataIndex: 'strategy_version', width: 120, render: (value: string) => value || '—' },
            { title: '模型版本', dataIndex: 'model_version', width: 120, render: (value: string) => value || '—' },
            {
              title: '风控结果',
              dataIndex: 'risk_result',
              width: 160,
              render: (value: string) => (
                <Tag bordered={false} color={value === 'approved' ? 'green' : value?.startsWith('rejected') ? 'red' : undefined}>
                  {statusLabel(value)}
                </Tag>
              ),
            },
          ]}
        />
      </Card>
    </div>
  );
}
