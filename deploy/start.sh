#!/usr/bin/env bash
# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
# 一键启动前后端（postgres + redis + api + engine + frontend）。
# 用法：
#   cd deploy && ./start.sh
# 可选环境变量：
#   POSTGRES_PASSWORD  数据库密码（未设时用开发默认值，仅本地用）
#   ANTHROPIC_API_KEY  LLM Key（未设则以无 AI 模式运行）
#   FRONTEND_PORT      前端对外端口（默认 5173）
set -euo pipefail

cd "$(dirname "$0")"

FRONTEND_PORT="${FRONTEND_PORT:-5173}"

# 本地默认密码（仅开发用；生产请显式设置 POSTGRES_PASSWORD）
if [ -z "${POSTGRES_PASSWORD:-}" ]; then
  POSTGRES_PASSWORD="astock_dev_pwd"
  echo "[start] 未设置 POSTGRES_PASSWORD，使用开发默认值（生产请显式设置）"
fi

# 关键：把变量写入 deploy/.env，让 docker compose 与本脚本读到同一份配置。
# 仅靠 export 在部分 shell / compose 版本下不会进入 compose 的变量插值上下文
# （表现为 "POSTGRES_PASSWORD is not set" 警告、FRONTEND_PORT 端口映射回退默认值，
#  导致脚本探测端口与实际映射端口不一致而误报未就绪）。
cat > .env <<EOF
POSTGRES_PASSWORD=${POSTGRES_PASSWORD}
FRONTEND_PORT=${FRONTEND_PORT}
ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY:-}
EOF
echo "[start] 已写入 deploy/.env（FRONTEND_PORT=${FRONTEND_PORT}）"

# 兼容 docker compose v2 与旧版 docker-compose
if docker compose version >/dev/null 2>&1; then
  DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  DC="docker-compose"
else
  echo "[start] 未找到 docker compose，请先安装 Docker。" >&2
  exit 1
fi

echo "[start] 构建并启动全部服务..."
# 显式 --env-file 双保险，确保变量进入 compose 插值上下文
$DC --env-file .env up -d --build

# 等待前端可访问（探测端口用同一份 .env 的 FRONTEND_PORT，与实际映射端口一致）
URL="http://localhost:${FRONTEND_PORT}"
echo "[start] 等待前端就绪：${URL} ..."
for i in $(seq 1 60); do
  if curl -fsS "${URL}" >/dev/null 2>&1; then
    echo ""
    echo "========================================================"
    echo "  部署完成 ✅"
    echo "  前端访问地址： ${URL}"
    echo "  后端 API：     http://localhost:8000/api/v1"
    echo "  API 文档：     http://localhost:8000/docs"
    echo "========================================================"
    echo "  查看日志： $DC logs -f"
    echo "  停止服务： $DC down"
    exit 0
  fi
  sleep 3
done

echo "[start] 前端在 3 分钟内未就绪，请检查日志： $DC logs" >&2
exit 1
