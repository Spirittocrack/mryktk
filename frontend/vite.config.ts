// 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 后端端口可用环境变量 BACKEND_PORT 覆盖（默认 8000），与本地一键脚本联动
const backendPort = process.env.BACKEND_PORT ?? '8000';

// Vite 默认单进程构建；容器为 4 核，无需额外并发控制。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // 开发期将 /api 代理到后端 FastAPI
      '/api': {
        target: `http://localhost:${backendPort}`,
        changeOrigin: true,
      },
    },
  },
});
