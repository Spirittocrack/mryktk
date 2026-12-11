// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { useEffect, useState } from 'react';
import { Button, Card, Descriptions, Radio, Space } from 'antd';
import ReactECharts from 'echarts-for-react';
import { get, post } from '../api/client';
import { useQuery } from '@tanstack/react-query';
import { useAccount } from '../account';

interface BacktestResult {
  ai_mode: string;
  trading_cycle: 'T0' | 'T1';
  strategy_version: string;
  initial_equity: string;
  final_equity: string;
  metrics: Record<string, unknown>;
  equity_curve: string[];
}

/** 回测与模拟（tech-spec §4.7）：支持"无 AI vs 加 AI"对照。 */
export default function Backtest() {
  const { account, params, path } = useAccount();
  const [aiMode, setAiMode] = useState<'NO_AI' | 'WITH_AI'>('NO_AI');
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => { setResult(null); }, [account]);
  const { data: persistedResult, refetch } = useQuery({
    queryKey: ['latest-backtest', account],
    queryFn: () => get<BacktestResult | null>('/backtest', params),
  });
  const visibleResult = result ?? persistedResult;

  const run = async () => {
    setLoading(true);
    try {
      const r = await post<BacktestResult>(path('/backtest'), { strategy: 'trend_rs', ai_mode: aiMode });
      setResult(r);
      refetch();
    } finally {
      setLoading(false);
    }
  };

  const option = {
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: (visibleResult?.equity_curve ?? []).map((_, i) => i) },
    yAxis: { type: 'value', scale: true },
    series: [{ name: '权益', type: 'line', data: (visibleResult?.equity_curve ?? []).map(Number) }],
  };

  return (
    <Card
      title="回测与模拟"
      extra={
        <Space>
          <Radio.Group value={aiMode} onChange={(e) => setAiMode(e.target.value)}>
            <Radio.Button value="NO_AI">无 AI</Radio.Button>
            <Radio.Button value="WITH_AI">加 AI</Radio.Button>
          </Radio.Group>
          <Button type="primary" loading={loading} onClick={run}>
            发起回测
          </Button>
        </Space>
      }
    >
      {visibleResult && (
        <>
          <Descriptions column={3} size="small" style={{ marginBottom: 16 }}>
            <Descriptions.Item label="交易制度">{visibleResult.trading_cycle === 'T0' ? 'T+0 当日回转' : 'T+1 次日可卖'}</Descriptions.Item>
            <Descriptions.Item label="策略版本">{visibleResult.strategy_version}</Descriptions.Item>
            <Descriptions.Item label="AI 模式">{visibleResult.ai_mode}</Descriptions.Item>
            <Descriptions.Item label="初始权益">{visibleResult.initial_equity}</Descriptions.Item>
            <Descriptions.Item label="期末权益">{visibleResult.final_equity}</Descriptions.Item>
            {Object.entries(visibleResult.metrics).map(([k, v]) => (
              <Descriptions.Item key={k} label={k}>
                {String(v)}
              </Descriptions.Item>
            ))}
          </Descriptions>
          <ReactECharts option={option} style={{ height: 320 }} />
        </>
      )}
    </Card>
  );
}
