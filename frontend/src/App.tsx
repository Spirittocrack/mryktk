import { lazy, Suspense, useState } from 'react';
import { Link, Route, Routes, useLocation } from 'react-router-dom';
import { Button, Drawer, Menu, Popover, Segmented, Tag } from 'antd';
import { useIsFetching, useQuery, useQueryClient } from '@tanstack/react-query';
import { get } from './api/client';
import type { Overview } from './api/types';
import { statusLabel } from './ui/format';
import OverviewPage from './pages/Overview';
import Icon from './ui/Icon';
import { AccountProvider, useAccount } from './account';

const Watchlist = lazy(() => import('./pages/Watchlist'));
const Positions = lazy(() => import('./pages/Positions'));
const OrdersTrades = lazy(() => import('./pages/OrdersTrades'));
const AiDecisions = lazy(() => import('./pages/AiDecisions'));
const RiskCenter = lazy(() => import('./pages/RiskCenter'));
const Backtest = lazy(() => import('./pages/Backtest'));
const Settings = lazy(() => import('./pages/Settings'));

const NAV = [
  { key: '/', label: '账户总览', icon: 'overview', description: '看清资产全貌，让每一步决策都有依据。' },
  { key: '/watchlist', label: '自选标的', icon: 'watchlist', description: '关注当前账户可交易品种，发现值得跟踪的机会。' },
  { key: '/positions', label: '持仓', icon: 'positions', description: '掌握持仓与可卖数量，从容管理资产。' },
  { key: '/orders', label: '委托与成交', icon: 'orders', description: '每一笔委托，都有清晰可追溯的记录。' },
  { key: '/ai-decisions', label: 'AI 决策', icon: 'ai', description: '查看信号依据、策略版本与风控结果。' },
  { key: '/risk', label: '风险中心', icon: 'risk', description: '了解交易边界，保持对策略的控制。' },
  { key: '/backtest', label: '回测与模拟', icon: 'backtest', description: '用历史数据观察策略，理解收益与风险。' },
  { key: '/settings', label: '系统设置', icon: 'settings', description: '查看账户、策略与数据来源。' },
];

function AppShell() {
  const location = useLocation();
  const { account, setAccount, params } = useAccount();
  const qc = useQueryClient();
  const fetching = useIsFetching();
  const [menuOpen, setMenuOpen] = useState(false);
  const { data, isError } = useQuery({ queryKey: ['overview', account], queryFn: () => get<Overview>('/overview', params) });
  const current = NAV.find(n => n.key === location.pathname) ?? NAV[0];
  const navigation = <Menu mode="inline" selectedKeys={[location.pathname]}
    onClick={() => setMenuOpen(false)} items={NAV.map(n => ({ key: n.key,
      icon: <span className="nav-icon"><Icon name={n.icon} size={16} /></span>, label: <Link to={n.key}>{n.label}</Link>,
    }))} />;
  const brand = <Link to="/" className="brand"><span className="brand-mark"><Icon name="backtest" size={22} /></span>
    <span>量化交易<small>多制度资产工作台</small></span></Link>;
  const strategy = data?.status_bar.strategy;
  const strategyPopover = strategy ? (
    <div className="strategy-popover">
      <div className="strategy-popover-head"><strong>{strategy.display_name}</strong><span>v{strategy.version}</span></div>
      <p>{strategy.summary}</p>
      <ul>{strategy.rules.map(rule => <li key={rule}>{rule}</li>)}</ul>
      <div className="strategy-popover-state">
        <span><i className={`status-dot ${data?.status_bar.strategy_state === 'RUNNING' ? '' : 'neutral'}`} />
          {statusLabel(data?.status_bar.strategy_state)}</span>
        <span>
          <Tag color={data?.status_bar.trading_cycle === 'T0' ? 'cyan' : 'blue'} bordered={false}>
            {data?.status_bar.trading_cycle === 'T0' ? 'T+0' : 'T+1'}
          </Tag>
          <Tag color={data?.status_bar.account_mode === 'LIVE' ? 'red' : 'default'} bordered={false}>
            {data?.status_bar.account_mode === 'LIVE' ? '实盘' : '模拟盘'}
          </Tag>
        </span>
      </div>
    </div>
  ) : <span className="secondary-text">策略信息加载中…</span>;

  return <div className="app-shell">
    <a className="skip-link" href="#main-content">跳转到主要内容</a>
    <aside className="sidebar">
      {brand}<div className="nav-caption">工作空间</div><nav aria-label="主导航">{navigation}</nav>
      <div className="sidebar-note"><Icon name="risk" /><span>规则先行，稳健执行<small>策略建议经独立风控审核</small></span></div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="topbar-leading"><Button className="mobile-menu" type="text" aria-label="打开导航" icon={<Icon name="menu" />} onClick={() => setMenuOpen(true)} />
          <span className="breadcrumb">工作空间 <span>/</span> <strong>{current.label}</strong></span></div>
        <div className="topbar-status">
          <Segmented
            className="account-switch"
            value={account}
            onChange={value => setAccount(value as 'T1' | 'T0')}
            options={[{ label: 'T+1 股票', value: 'T1' }, { label: 'T+0 债券', value: 'T0' }]}
            aria-label="切换交易账户"
          />
          {isError && <Tag color="orange">数据更新失败</Tag>}
          {data?.quote_stale && <Tag color="orange">行情非实时</Tag>}
          <Popover content={strategyPopover} placement="bottomRight" trigger={["hover", "focus"]}>
            <button className="strategy-chip" type="button" aria-label="查看当前交易策略">
              <span className="strategy-chip-icon"><Icon name="ai" size={15} /></span>
              <span><small>交易策略</small><strong>{strategy?.display_name ?? '策略待获取'}</strong></span>
              {strategy?.version && <em>v{strategy.version}</em>}
            </button>
          </Popover>
        </div>
      </header>
      <main id="main-content" className="main-content" tabIndex={-1}>
        <div className="page-heading"><div><h1>{current.label}</h1><p>{current.description}</p></div>
          <Button icon={<Icon name="refresh" />} loading={fetching > 0}
            onClick={() => void qc.refetchQueries({ type: 'active' })}>刷新数据</Button></div>
        <Suspense fallback={<div className="route-loading" aria-live="polite">正在载入页面…</div>}>
          <Routes>
            <Route path="/" element={<OverviewPage />} /><Route path="/watchlist" element={<Watchlist />} />
            <Route path="/positions" element={<Positions />} /><Route path="/orders" element={<OrdersTrades />} />
            <Route path="/ai-decisions" element={<AiDecisions />} /><Route path="/risk" element={<RiskCenter />} />
            <Route path="/backtest" element={<Backtest />} /><Route path="/settings" element={<Settings />} />
            <Route path="*" element={<div className="empty-panel">页面不存在。<Link to="/">返回账户总览</Link></div>} />
          </Routes>
        </Suspense>
        <footer className="workspace-footer">沪深市场量化交易 · T+0 / T+1 账户独立 · 金额单位：人民币元</footer>
      </main>
    </div>
    <Drawer title="量化交易" placement="left" width={272} open={menuOpen} onClose={() => setMenuOpen(false)}>
      <nav aria-label="移动端导航">{navigation}</nav>
    </Drawer>
  </div>;
}

export default function App() {
  return <AccountProvider><AppShell /></AccountProvider>;
}
