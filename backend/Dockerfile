# 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
FROM python:3.11-slim

WORKDIR /app

# 先只拷依赖清单，装第三方依赖（利用层缓存；-c constraints.txt 锁定版本消除回溯）。
# 此步显式列出核心依赖直接安装，不装项目自身（源码尚未拷入，装项目会因缺 common/ 等包目录失败）。
# 核心依赖均为纯 Python / manylinux 预编译 wheel（含 psycopg[binary]），无需编译器。
# 重型数据包 pandas/numpy/pyarrow/akshare/baostock 归 pyproject 的 [data] 组，默认不装。
COPY pyproject.toml constraints.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -c constraints.txt \
      fastapi "uvicorn[standard]" pydantic pydantic-settings sqlalchemy alembic \
      "psycopg[binary]" redis apscheduler pyyaml httpx

# 再拷源码并安装项目自身（此时 common/pkg/engine/app/backtest 包目录已存在）。
COPY . .
RUN pip install --no-cache-dir --no-deps -c constraints.txt .

# 默认起 api；engine 由 compose command 覆盖为 python -m engine.runner
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
