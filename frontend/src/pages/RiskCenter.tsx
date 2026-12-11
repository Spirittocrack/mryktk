// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { App as AntApp, Button, Card, Descriptions, Popconfirm, Space, Table } from 'antd';
import { get, post } from '../api/client';
import type { RiskInfo } from '../api/types';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import { useAccount } from '../account';

/** 风险中心（tech-spec §4.6）：仓位限制、亏损阈值、异常事件、紧急停止入口。 */
export default function RiskCenter() {
  const { account, params, path: accountPath } = useAccount();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setPage(1); }, [account]);
  const qc = useQueryClient();
  const { message } = AntApp.useApp();
  const { data, isLoading } = useQuery({
    queryKey: ['risk', account],
    queryFn: () => get<RiskInfo>('/risk', params),
  });

  const doControl = async (path: string, label: string) => {
    await post(accountPath(path), { reason: 'manual from risk center' });
    message.success(`${label} 已执行`);
    qc.invalidateQueries({ queryKey: ['risk', account] });
    qc.invalidateQueries({ queryKey: ['overview', account] });
  };

  const columns = [
    { title: 'Trace', dataIndex: 'trace_id' },
    { title: '结果', dataIndex: 'result' },
    { title: '拒绝原因', dataIndex: 'reject_reason' },
    { title: '检查项', dataIndex: 'checks', render: (v: string[]) => v.join(', ') },
  ];

  return (
    <div>
      <Card
        title="风控参数与运行态"
        loading={isLoading}
        style={{ marginBottom: 16 }}
        extra={
          <Space>
            <Button onClick={() => doControl('/control/pause', '暂停')}>暂停新开仓</Button>
            <Button onClick={() => doControl('/control/resume', '恢复')}>恢复</Button>
            {/* 紧急停止语义：停新单+撤可撤单+继续收报，不杀进程、不清仓 */}
            <Popconfirm
              title="紧急停止"
              description="将停止新单并撤销可撤未成交单（不清仓）。确认？"
              onConfirm={() => doControl('/control/emergency-stop', '紧急停止')}
            >
              <Button danger>紧急停止</Button>
            </Popconfirm>
          </Space>
        }
      >
        <Descriptions column={2} size="small">
          {Object.entries(data?.params ?? {}).map(([k, v]) => (
            <Descriptions.Item key={k} label={k}>
              {String(v)}
            </Descriptions.Item>
          ))}
        </Descriptions>
      </Card>

      <Card title="风险事件">
        <Table rowKey="trace_id" columns={columns} dataSource={data?.events ?? []} pagination={{
          current: page,
          pageSize,
          total: data?.events.length ?? 0,
          showSizeChanger: true,
          pageSizeOptions: PAGE_SIZE_OPTIONS,
          showTotal: (total, range) => `第 ${range[0]}–${range[1]} 条 · 共 ${total} 条`,
          locale: { items_per_page: '条 / 页' },
          onChange: (nextPage, nextSize) => {
            setPage(nextSize !== pageSize ? 1 : nextPage);
            setPageSize(nextSize);
          },
        }} />
      </Card>
    </div>
  );
}
