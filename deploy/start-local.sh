#!/usr/bin/env bash
# 无 Docker 本地一键启动：venv 起后端(api) + Vite 起前端。
#
# 说明：MVP 下 api 使用持久化 sqlite（backend/data/astock_local.db），无需 postgres/redis
#       即可跑通页面联调；服务重启会继续读取原有账户、自选股与交易记录。
#       （生产/完整 engine 长驻链路仍建议用 deploy/start.sh 的 Docker 方式。）
#
# 用法：
#   cd deploy && ./start-local.sh
# 可选环境变量：
#   BACKEND_PORT   后端端口（默认 8000）
#   FRONTEND_PORT  前端端口（默认 5173）
#   ANTHROPIC_API_KEY  LLM Key（未设则以无 AI 模式运行）
set -euo pipefail

cd "$(dirname "$0")/.."   # 到仓库根目录
ROOT="$(pwd)"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
export BACKEND_PORT   # 传给 vite.config，使 /api 代理指向正确后端端口

command -v python3 >/dev/null 2>&1 || { echo "[start-local] 需要 python3" >&2; exit 1; }
command -v node   >/dev/null 2>&1 || { echo "[start-local] 需要 Node.js（前端）" >&2; exit 1; }

PIDS=()
cleanup() {
  echo ""
  echo "[start-local] 停止服务..."
  for pid in "${PIDS[@]:-}"; do kill "$pid" 2>/dev/null || true; done
}
trap cleanup INT TERM EXIT

# ---------- 后端 ----------
echo "[start-local] 准备后端虚拟环境..."
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install -q --upgrade pip
# 用锁定版本安装，消除依赖解析回溯
pip install -q -e ".[dev]" -c constraints.txt

echo "[start-local] 启动后端 api（持久化 sqlite，无需 postgres/redis）: http://localhost:${BACKEND_PORT}"
# 未设 DATABASE_URL 时代码默认本地 sqlite
uvicorn app.main:app --host 0.0.0.0 --port "${BACKEND_PORT}" &
PIDS+=($!)

# ---------- 前端 ----------
echo "[start-local] 准备前端依赖..."
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install --no-audit --no-fund
fi

echo "[start-local] 启动前端 dev（/api 代理到后端）..."
# 前端 dev 端口与代理目标：vite.config 默认 5173 + 代理到 :8000；如改端口用 --port
npm run dev -- --host --port "${FRONTEND_PORT}" &
PIDS+=($!)

# 等待前端就绪
URL="http://localhost:${FRONTEND_PORT}"
echo "[start-local] 等待前端就绪：${URL} ..."
for _ in $(seq 1 40); do
  if curl -fsS "${URL}" >/dev/null 2>&1; then
    echo ""
    echo "========================================================"
    echo "  本地启动完成 ✅（无需 Docker）"
    echo "  前端访问地址： ${URL}"
    echo "  后端 API：     http://localhost:${BACKEND_PORT}/api/v1"
    echo "  API 文档：     http://localhost:${BACKEND_PORT}/docs"
    echo "========================================================"
    echo "  按 Ctrl+C 停止全部服务。"
    break
  fi
  sleep 2
done

# 保持前台，Ctrl+C 触发 cleanup
wait
