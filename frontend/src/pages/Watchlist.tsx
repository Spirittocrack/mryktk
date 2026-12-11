// 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import { useEffect, useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AutoComplete,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Popconfirm,
  Radio,
  Row,
  Space,
  Statistic,
  Table,
  Tag,
  Typography,
  message,
} from 'antd';
import ReactECharts from 'echarts-for-react';
import { del, get, post } from '../api/client';
import StockIdentity from '../ui/StockIdentity';
import { DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS } from '../ui/tablePagination';
import type {
  KlineFreq,
  SecurityDetail,
  SecuritySearchResp,
  WatchlistQuoteItem,
  WatchlistResp,
} from '../api/types';
import { useAccount } from '../account';

const { Text } = Typography;

const FREQS: { label: string; value: KlineFreq }[] = [
  { label: '5分', value: '5m' },
  { label: '15分', value: '15m' },
  { label: '30分', value: '30m' },
  { label: '60分', value: '60m' },
  { label: '日线', value: '1d' },
  { label: '周线', value: '1w' },
];

/** A 股涨红跌绿（与国内行情软件一致，勿用欧美配色）。 */
const UP = '#cf1322';
const DOWN = '#389e0d';

function num(value?: string | null): number | null {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** 涨跌幅着色文本。 */
function ChangeText({ pct }: { pct?: string | null }) {
  const v = num(pct);
  if (v === null) return <Text type="secondary">—</Text>;
  return (
    <Text strong style={{ color: v >= 0 ? UP : DOWN }}>
      {v >= 0 ? '+' : ''}
      {v.toFixed(2)}%
    </Text>
  );
}

/** 多因子综合分：>0 看多、<0 看空，颜色与强度对应。 */
function ConvictionTag({ value }: { value?: string | null }) {
  const v = num(value);
  if (v === null) return <Tag>数据不足</Tag>;
  const color = v >= 0.25 ? 'red' : v <= -0.2 ? 'green' : 'default';
  const label = v >= 0.25 ? '看多' : v <= -0.2 ? '看空' : '中性';
  return (
    <Tag color={color}>
      {label} {v.toFixed(4)}
    </Tag>
  );
}

export default function WatchlistPage() {
  const { account, params, path } = useAccount();
  const qc = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [freq, setFreq] = useState<KlineFreq>('1d');
  const [keyword, setKeyword] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  useEffect(() => { setSelected(null); setKeyword(''); setPage(1); }, [account]);

  const { data: list, isLoading } = useQuery({
    queryKey: ['watchlist', account],
    queryFn: () => get<WatchlistResp>('/watchlist', params),
    // 盘中行情需要刷新；免费源有限频，15s 足够
    refetchInterval: 15000,
  });

  const items = list?.items ?? [];
  const activeSymbol = selected ?? items[0]?.symbol ?? null;

  // 搜索联想：输入≥1 字符才请求，避免空转
  const { data: searchResp, isFetching: searching } = useQuery({
    queryKey: ['securities-search', account, keyword],
    queryFn: () => get<SecuritySearchResp>('/securities/search', { ...params, q: keyword, limit: 10 }),
    enabled: keyword.trim().length > 0,
  });

  const { data: detail, isLoading: detailLoading } = useQuery({
    queryKey: ['security-detail', account, activeSymbol, freq],
    queryFn: () =>
      get<SecurityDetail>(`/securities/${activeSymbol}/detail`, { ...params, freq, bars: 120 }),
    enabled: !!activeSymbol,
    refetchInterval: 30000,
  });

  const addMutation = useMutation({
    mutationFn: (symbol: string) => post(path('/watchlist'), { symbol }),
    onSuccess: (_data, symbol) => {
      message.success(`已添加 ${symbol}`);
      setKeyword('');
      qc.invalidateQueries({ queryKey: ['watchlist', account] });
    },
    onError: () => message.error('添加失败，请重试'),
  });

  const removeMutation = useMutation({
    mutationFn: (symbol: string) => del(path(`/watchlist/${symbol}`)),
    onSuccess: (_data, symbol) => {
      message.success(`已移除 ${symbol}`);
      if (activeSymbol === symbol) setSelected(null);
      qc.invalidateQueries({ queryKey: ['watchlist', account] });
    },
    onError: () => message.error('移除失败，请重试'),
  });

  const searchOptions = useMemo(
    () =>
      (searchResp?.items ?? []).map((h) => ({
        value: h.symbol,
        label: (
          <Space>
            <Text strong>{h.name}</Text>
            <Text type="secondary">{h.symbol}</Text>
            <Tag>{h.market_label}</Tag>
          </Space>
        ),
      })),
    [searchResp],
  );

  const bars = detail?.bars ?? [];
  const ind = detail?.indicators ?? {};

  // ---------- 图表 ----------

  const axisData = bars.map((b) => b.ts.replace('T', ' ').slice(0, 16));

  /** 主图：K 线 + 均线 + BOLL 通道。 */
  const klineOption = useMemo(() => {
    // ECharts candlestick 数据顺序固定为 [开, 收, 低, 高]
    const candles = bars.map((b) => [
      Number(b.open),
      Number(b.close),
      Number(b.low),
      Number(b.high),
    ]);
    const closes = bars.map((b) => Number(b.close));
    const ma = (window: number) =>
      closes.map((_, i) =>
        i < window - 1
          ? null
          : Number(
              (
                closes.slice(i - window + 1, i + 1).reduce((a, b) => a + b, 0) / window
              ).toFixed(3),
            ),
      );
    // 布林带只有最新一期的标量值，以水平参考线呈现（不是历史通道）
    const bollUpper = num(ind.boll?.upper);
    const bollLower = num(ind.boll?.lower);

    return {
      animation: false,
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      legend: { data: ['K线', 'MA5', 'MA10', 'MA20', 'MA60'] },
      grid: { left: 60, right: 60, top: 40, bottom: 40 },
      xAxis: { type: 'category', data: axisData, boundaryGap: true },
      yAxis: { type: 'value', scale: true },
      dataZoom: [
        { type: 'inside', start: 50, end: 100 },
        { type: 'slider', start: 50, end: 100, height: 18, bottom: 8 },
      ],
      series: [
        {
          name: 'K线',
          type: 'candlestick',
          data: candles,
          itemStyle: {
            color: UP,
            color0: DOWN,
            borderColor: UP,
            borderColor0: DOWN,
          },
          markLine:
            bollUpper !== null && bollLower !== null
              ? {
                  symbol: 'none',
                  label: { formatter: '{b}' },
                  data: [
                    { name: 'BOLL上轨', yAxis: bollUpper, lineStyle: { color: '#faad14' } },
                    { name: 'BOLL下轨', yAxis: bollLower, lineStyle: { color: '#faad14' } },
                  ],
                }
              : undefined,
        },
        { name: 'MA5', type: 'line', data: ma(5), smooth: true, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'MA10', type: 'line', data: ma(10), smooth: true, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'MA20', type: 'line', data: ma(20), smooth: true, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'MA60', type: 'line', data: ma(60), smooth: true, showSymbol: false, lineStyle: { width: 1 } },
      ],
    };
  }, [bars, axisData, ind.boll]);

  /** 成交量柱状图（按当根涨跌着色）。 */
  const volumeOption = useMemo(
    () => ({
      animation: false,
      tooltip: { trigger: 'axis' },
      grid: { left: 60, right: 60, top: 20, bottom: 30 },
      xAxis: { type: 'category', data: axisData },
      yAxis: { type: 'value' },
      series: [
        {
          name: '成交量',
          type: 'bar',
          data: bars.map((b) => ({
            value: Number(b.volume),
            itemStyle: { color: Number(b.close) >= Number(b.open) ? UP : DOWN },
          })),
        },
      ],
    }),
    [bars, axisData],
  );

  /** MACD 副图：DIF/DEA 线 + BAR 柱（用收盘价序列重算，保证有历史曲线）。 */
  const macdOption = useMemo(() => {
    const closes = bars.map((b) => Number(b.close));
    const emaSeries = (period: number): (number | null)[] => {
      if (closes.length < period) return closes.map(() => null);
      const alpha = 2 / (period + 1);
      const out: (number | null)[] = Array(period - 1).fill(null);
      let prev = closes.slice(0, period).reduce((a, b) => a + b, 0) / period;
      out.push(prev);
      for (let i = period; i < closes.length; i += 1) {
        prev = prev + alpha * (closes[i] - prev);
        out.push(prev);
      }
      return out;
    };
    const e12 = emaSeries(12);
    const e26 = emaSeries(26);
    const dif = e12.map((v, i) => (v === null || e26[i] === null ? null : v - (e26[i] as number)));
    // DEA = DIF 的 9 期 EMA（跳过前导 null）
    const dea: (number | null)[] = [];
    let prevDea: number | null = null;
    const alpha9 = 2 / 10;
    const validDif = dif.filter((v) => v !== null) as number[];
    let seenValid = 0;
    dif.forEach((v) => {
      if (v === null) {
        dea.push(null);
        return;
      }
      seenValid += 1;
      if (seenValid < 9) {
        dea.push(null);
      } else if (seenValid === 9) {
        prevDea = validDif.slice(0, 9).reduce((a, b) => a + b, 0) / 9;
        dea.push(prevDea);
      } else {
        prevDea = (prevDea as number) + alpha9 * (v - (prevDea as number));
        dea.push(prevDea);
      }
    });
    const bar = dif.map((v, i) => (v === null || dea[i] === null ? null : 2 * (v - (dea[i] as number))));

    return {
      animation: false,
      tooltip: { trigger: 'axis' },
      legend: { data: ['DIF', 'DEA', 'MACD'] },
      grid: { left: 60, right: 60, top: 30, bottom: 30 },
      xAxis: { type: 'category', data: axisData },
      yAxis: { type: 'value', scale: true },
      series: [
        { name: 'DIF', type: 'line', data: dif, showSymbol: false, lineStyle: { width: 1 } },
        { name: 'DEA', type: 'line', data: dea, showSymbol: false, lineStyle: { width: 1 } },
        {
          name: 'MACD',
          type: 'bar',
          data: bar.map((v) => ({
            value: v,
            itemStyle: { color: (v ?? 0) >= 0 ? UP : DOWN },
          })),
        },
      ],
    };
  }, [bars, axisData]);

  const columns = [
    {
      title: '标的',
      render: (_: unknown, row: WatchlistQuoteItem) => (
        <StockIdentity symbol={row.symbol} name={row.name} />
      ),
    },
    {
      title: '现价',
      dataIndex: 'price',
      align: 'right' as const,
      render: (price: string | null, row: WatchlistQuoteItem) => {
        const pct = num(row.change_pct);
        return (
          <Text strong style={{ color: pct === null ? undefined : pct >= 0 ? UP : DOWN }}>
            {price ?? '—'}
          </Text>
        );
      },
    },
    {
      title: '涨跌幅',
      dataIndex: 'change_pct',
      align: 'right' as const,
      render: (pct: string | null) => <ChangeText pct={pct} />,
    },
    {
      title: '状态',
      dataIndex: 'stale',
      render: (stale: boolean) => (stale ? <Tag color="orange">非实时</Tag> : <Tag color="green">实时</Tag>),
    },
    {
      title: '操作',
      render: (_: unknown, row: WatchlistQuoteItem) => (
        <Popconfirm
          title={`移除 ${row.name ?? row.symbol}？`}
          onConfirm={() => removeMutation.mutate(row.symbol)}
        >
          <Button type="link" danger size="small">
            移除
          </Button>
        </Popconfirm>
      ),
    },
  ];

  return (
    <div>
      <Card title={account === 'T0' ? 'T+0 自选标的' : 'T+1 自选股票'} style={{ marginBottom: 16 }}>
        <Space style={{ marginBottom: 12 }}>
          <AutoComplete
            style={{ width: 360 }}
            options={searchOptions}
            value={keyword}
            onChange={setKeyword}
            onSelect={(symbol) => addMutation.mutate(symbol)}
            placeholder={account === 'T0' ? '搜索债券 / 可转债 / 债券或货币 ETF' : '搜索股票代码 / 名称 / 拼音首字母，选中即添加'}
            notFoundContent={searching ? '搜索中…' : keyword ? '无匹配标的' : null}
          />
        </Space>
        <Table
          rowKey="symbol"
          size="small"
          loading={isLoading}
          dataSource={items}
          columns={columns}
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
          onRow={(row) => ({
            onClick: () => setSelected(row.symbol),
            style: {
              cursor: 'pointer',
              background: row.symbol === activeSymbol ? '#e6f4ff' : undefined,
            },
          })}
          locale={{ emptyText: <Empty description="暂无自选股，搜索添加" /> }}
        />
      </Card>

      {activeSymbol && (
        <>
          <Card
            title={
              <Space>
                <span>
                  {detail?.name ?? activeSymbol} <Text type="secondary">{activeSymbol}</Text>
                </span>
                {detail?.stale && <Tag color="orange">行情过期 / 非实时</Tag>}
                <ConvictionTag value={detail?.conviction} />
              </Space>
            }
            extra={
              <Radio.Group
                size="small"
                value={freq}
                onChange={(e) => setFreq(e.target.value as KlineFreq)}
                options={FREQS}
                optionType="button"
              />
            }
            loading={detailLoading}
            style={{ marginBottom: 16 }}
          >
            <Row gutter={16} style={{ marginBottom: 16 }}>
              <Col span={4}>
                <Statistic title="现价" value={detail?.price ?? '—'} />
              </Col>
              <Col span={4}>
                <Statistic title="昨收" value={detail?.prev_close ?? '—'} />
              </Col>
              <Col span={4}>
                <Card size="small" bordered={false}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    涨跌幅
                  </Text>
                  <div style={{ fontSize: 24 }}>
                    <ChangeText pct={detail?.change_pct} />
                  </div>
                </Card>
              </Col>
              <Col span={4}>
                <Statistic title="RSI14" value={ind.rsi14 ?? '—'} />
              </Col>
              <Col span={4}>
                <Statistic title="ATR14" value={ind.atr14 ?? '—'} />
              </Col>
              <Col span={4}>
                <Statistic title="量比" value={ind.volume_ratio ?? '—'} />
              </Col>
            </Row>

            <Descriptions size="small" column={4} bordered>
              <Descriptions.Item label="MA5">{ind.ma5 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MA10">{ind.ma10 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MA20">{ind.ma20 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MA60">{ind.ma60 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MACD DIF">{ind.macd?.dif ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MACD DEA">{ind.macd?.dea ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="MACD BAR">{ind.macd?.bar ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="RSI6">{ind.rsi6 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="KDJ K">{ind.kdj?.k ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="KDJ D">{ind.kdj?.d ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="KDJ J">{ind.kdj?.j ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="20日涨幅">{ind.rs20 ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="BOLL上轨">{ind.boll?.upper ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="BOLL中轨">{ind.boll?.mid ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="BOLL下轨">{ind.boll?.lower ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="BOLL %B">{ind.boll?.percent_b ?? '—'}</Descriptions.Item>
            </Descriptions>

            {detail?.conviction_reason && (
              <div style={{ marginTop: 12 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  多因子评分依据：{detail.conviction_reason}
                </Text>
              </div>
            )}
          </Card>

          {bars.length === 0 ? (
            <Card>
              <Empty description="暂无 K 线数据（行情源限频或该周期无数据）" />
            </Card>
          ) : (
            <>
              <Card title="K 线 + 均线 + 布林带" style={{ marginBottom: 16 }}>
                <ReactECharts option={klineOption} style={{ height: 400 }} notMerge />
              </Card>
              <Row gutter={16}>
                <Col span={12}>
                  <Card title="成交量">
                    <ReactECharts option={volumeOption} style={{ height: 240 }} notMerge />
                  </Card>
                </Col>
                <Col span={12}>
                  <Card title="MACD(12,26,9)">
                    <ReactECharts option={macdOption} style={{ height: 240 }} notMerge />
                  </Card>
                </Col>
              </Row>
            </>
          )}
        </>
      )}
    </div>
  );
}
