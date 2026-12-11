// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ConfigProvider } from 'antd';
import { App as AntApp } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import App from './App';
import './styles.css';

// 全局 TanStack Query 客户端：表格/图表密集型后台的数据获取与缓存
const queryClient = new QueryClient({
  defaultOptions: {
    queries: { refetchInterval: 5000, staleTime: 2000 },
  },
});

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={{
      token: { colorPrimary: '#0071e3', colorInfo: '#0071e3', colorText: '#1d1d1f',
        colorTextSecondary: '#63636b', colorBgLayout: '#f5f5f7', colorBorderSecondary: '#ececf0',
        borderRadius: 12, fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
        controlHeight: 40, fontSize: 14 },
      components: { Card: { headerFontSize: 16, headerHeight: 60 }, Menu: { itemHeight: 44,
        itemBorderRadius: 10, itemSelectedBg: '#e8f1fc', itemSelectedColor: '#0063c6' },
        Table: { headerBg: '#fafafb', rowHoverBg: '#f7faff', cellPaddingBlock: 16 } },
    }}>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <AntApp>
            <App />
          </AntApp>
        </BrowserRouter>
      </QueryClientProvider>
    </ConfigProvider>
  </React.StrictMode>,
);
