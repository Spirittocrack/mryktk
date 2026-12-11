# AGENTS.md — A 股 AI 量化交易系统仓库约定

本仓库为「A 股 AI 量化交易系统（模拟盘 MVP，预留实盘）」，从 0 到 1 新建。Agent 在此仓库工作时遵循以下约定。

## 技术栈（已定，勿擅自更换）

- 后端：Python 3.11 + FastAPI + Pydantic v2 + SQLAlchemy 2.0 + Alembic + PostgreSQL 15 + Redis 7 + APScheduler
- 前端：React 18 + TypeScript + Vite + Ant Design 5 + ECharts 5 + TanStack Query
- 金额：后端 `decimal.Decimal`、DB `NUMERIC(20,4)`、对外字符串传输，**禁用 float 参与金额运算**

## 分层与依赖规则（严格单向）

```
engine: orchestration → domain → dal(接口) → dao(SQLAlchemy/Parquet)
pkg: 横切工具，可被各层调用，不依赖业务层
common: 跨 api/engine 共享契约（枚举/Pydantic/错误码）
```

- 领域间不横向直接调用，通过 orchestration 的事件总线传递。
- `api` 路由保持薄层：只做参数绑定 + 调 service + 响应转换；业务逻辑在 domain。
- `api` **不直接下单**，只读库 + 写控制指令；唯一下单主体为 `engine`。

## 硬约束（改代码时必须守住）

1. **A 股约束单一权威实现**：T+1、涨跌停/停牌、申报单位、费用生效日期只在 `pkg/astock_rules.py`，
   被 sim / ledger / backtest 共用。新增撮合/回测逻辑不得另写一份口径。
2. **幂等**：`client_order_id` 先持久化再发送（禁止内存 UUID/时间戳随机）；成交去重键
   `(account_id, trade_date, broker_trade_id)`（DB 唯一约束 + 内存实现同步保证）。
3. **AI 硬隔离**：AI 只产 `AISuggestion`（schema `extra=forbid`）；任何风控参数不接受 AI 写入。
4. **风控确定性、独立**：策略/AI 异常不得影响风控运行；预交易检查必须计入在途冻结。
5. **对账 unexplained 必须可归零**：改动账本/对账逻辑后，`tests/test_reconcile.py` 必须仍通过。
6. **凭证走环境变量**：DB 连接串、API Key 等禁止硬编码；`conf/*.yaml` 不放凭证。
7. **日志脱敏**：结构化日志用白名单字段，不 dump 整个对象，不输出敏感字段原文。

## 自检命令

```bash
cd backend && pytest && ruff check .      # 后端：单测 + lint
cd frontend && npm run typecheck && npm run build   # 前端：类型 + 构建
```

改动涉及 DB 模型时，需 `alembic revision --autogenerate` 生成迁移并检查。

## 提交规范

约定式提交：`<type>(<scope>): <subject>`。scope 用模块名（如 `risk`、`ledger`、`api`、`frontend`）。


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
