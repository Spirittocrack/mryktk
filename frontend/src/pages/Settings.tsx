// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Alert, Card, Descriptions, Table, Tag } from 'antd';
import { get } from '../api/client';
import type { SettingsInfo } from '../api/types';
import { statusLabel } from '../ui/format';
import QueryFeedback from '../ui/QueryFeedback';
import Icon from '../ui/Icon';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import { useAccount } from '../account';

const SOURCE_KINDS: Record<string, string> = { cache: '本地缓存', professional: '专业行情', free: '公开行情', history_only: '历史数据' };

export default function Settings() {
  const { account, params } = useAccount();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setPage(1); }, [account]);
  const { data, isLoading, isError, refetch } = useQuery({ queryKey: ['settings', account], queryFn: () => get<SettingsInfo>('/settings', params) });
  const mode = String(data?.account?.mode ?? '');
  const sources = data?.datasources?.sources ?? [];
  const enabledCount = sources.filter(s => s.enabled).length;
  return <div className="page-stack">
    <QueryFeedback error={isError} retry={refetch} cached={!!data} />
    <div className="settings-grid">
      <Card title={<span className="card-title-icon"><Icon name="positions" />账户信息</span>} loading={isLoading}>
        <Descriptions column={1} size="middle" colon={false}>
          <Descriptions.Item label="账户名称"><strong>{String(data?.account?.display_name ?? '—')}</strong></Descriptions.Item>
          <Descriptions.Item label="账户标识"><span className="mono">{String(data?.account?.account_id ?? '—')}</span></Descriptions.Item>
          <Descriptions.Item label="交易制度"><Tag color={account === 'T0' ? 'cyan' : 'blue'}>{account === 'T0' ? 'T+0 当日回转' : 'T+1 次日可卖'}</Tag></Descriptions.Item>
          <Descriptions.Item label="交易模式"><Tag color={mode === 'LIVE' ? 'red' : mode === 'SIM' ? 'blue' : undefined}>{statusLabel(mode)}</Tag></Descriptions.Item>
          <Descriptions.Item label="金额单位">人民币（元）</Descriptions.Item>
        </Descriptions>
      </Card>
      <Card title={<span className="card-title-icon"><Icon name="ai" />策略与运行</span>} loading={isLoading}>
        <Descriptions column={1} size="middle" colon={false}>
          <Descriptions.Item label="当前配置策略"><strong>{data?.strategy.display_name ?? '—'}</strong></Descriptions.Item>
          <Descriptions.Item label="策略版本">{data?.strategy.version ?? '—'}</Descriptions.Item>
          <Descriptions.Item label="控制状态"><Tag color={data?.runtime_state === 'RUNNING' ? 'green' : undefined}>{statusLabel(data?.runtime_state)}</Tag></Descriptions.Item>
          <Descriptions.Item label="策略说明">{data?.strategy.summary ?? '—'}</Descriptions.Item>
          <Descriptions.Item label="现金保护">现金不足时跳过买入，保留卖出判断</Descriptions.Item>
        </Descriptions>
      </Card>
    </div>
    <Card title="数据源" extra={<span className="card-caption">{enabledCount} / {sources.length} 已启用</span>}>
      <p className="section-description">配置的数据源按优先级排序，数值越小越优先。来源不可用时可自动降级。</p>
      <Table rowKey="name" loading={isLoading} pagination={{
          current: page,
          pageSize,
          total: sources.length,
          showSizeChanger: true,
          pageSizeOptions: PAGE_SIZE_OPTIONS,
          showTotal: (total, range) => `第 ${range[0]}–${range[1]} 条 · 共 ${total} 条`,
          locale: { items_per_page: '条 / 页' },
          onChange: (nextPage, nextSize) => {
            setPage(nextSize !== pageSize ? 1 : nextPage);
            setPageSize(nextSize);
          },
        }} scroll={{ x: 540 }}
        dataSource={[...sources].sort((a, b) => Number(a.priority ?? 0) - Number(b.priority ?? 0))}
        columns={[
          { title: '数据来源', dataIndex: 'name', render: (v: string) => <span className="source-name"><span className="source-avatar">{v.slice(0, 1).toUpperCase()}</span><strong>{v}</strong></span> },
          { title: '用途', dataIndex: 'kind', render: (v: string) => SOURCE_KINDS[v] ?? v },
          { title: '优先级', dataIndex: 'priority', render: (v: number) => <span className="priority-badge">{v}</span> },
          { title: '配置状态', dataIndex: 'enabled', render: (v: boolean) => <Tag bordered={false} color={v ? 'green' : 'default'}>{v ? '已启用' : '未启用'}</Tag> },
        ]} />
      <div className="settings-note"><Icon name="risk" /><span>这里展示配置状态，不代表各数据源当前连通性。</span></div>
    </Card>
    <Alert showIcon type="info" message="现金保护始终生效" description="买入前检查可用现金能否覆盖一手本金与手续费。卖出仍需满足策略信号、当前账户交易制度、行情和交易规则，现金不足不会触发强制清仓。" />
  </div>;
}
