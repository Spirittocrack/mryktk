> 📈 **free trading signals — daily picks** — [subscribe here](https://194-242-56-10.sslip.io/m/gh)

# A 股 AI 量化交易系统（模拟盘 MVP，预留实盘）

个人自用的 A 股量化交易系统。第一版为**双模拟盘**：T+1 股票账户与 T+0 债券类账户各有 50 万元独立本金；接入真实行情，在交易日自动运行，
按策略 + AI 分析产生意图，经**独立确定性风控**裁决后由**模拟撮合**成交，完整记账、对账、
并通过网页查看。券商实盘以适配器接口预留，MVP 不实现真实报单。

> 系统只保证「按规则执行、完整记录、控制风险」，**不承诺盈利，也不承诺达成收益目标的时间**。

## 架构

三进程模型（tech-spec §1.1）：

| 进程 | 职责 |
|------|------|
| `api`（FastAPI） | 只读查询 + 低频干预指令；**不直接下单** |
| `engine`（asyncio 长驻） | 交易日历状态机、行情、策略、AI、风控、订单、账本、对账；**唯一下单主体**，单账户单实例 |
| `gateway`（BrokerAdapter） | 交易执行抽象；MVP `SimBrokerAdapter` 模拟撮合，实盘 `QmtBrokerAdapter` 预留 |

分层（依赖自上而下，同层不互调）：`orchestration → domain → dal → dao`，`pkg` 横切可被各层调用。

## 目录

```
backend/
  app/         FastAPI：main / routers / schemas / deps（统一响应 + 脱敏异常处理器，读 DB）
  engine/
    runner.py       进程入口：单实例锁 + 恢复闸门 + 长驻 tick 循环 + 股票池构建
    orchestration/  状态机、交易循环(trading_loop)、日历加载、事件总线、恢复闸门、控制指令
    domain/         market(feed/sources/eastmoney/universe/validate/features/watchlist_service)
                    ・strategy(trend_rs/multi_factor)・ai・intent・risk・order・ledger・recon
    gateway/        BrokerAdapter 抽象 + Sim + QMT 占位
    dal/            Repository 接口 + 内存实现(测试) + SQL 实现(sql.py/watchlist.py，生产共享 DB)
    dao/            SQLAlchemy 模型 + 会话工厂
    engine_app.py   TradingEngine：信号->AI->意图->风控->委托->成交->账本 单一权威链路
  backtest/    事件驱动回测（复用 domain 撮合口径），指标计算
  common/      跨 api/engine 共享枚举、Pydantic 契约、错误码
  pkg/         money(Decimal)、trading_calendar、astock_rules、config、logging
  migrations/  Alembic
  conf/        config / datasources / risk_params / fee_schedule / trading_calendar（凭证走环境变量）
  tests/       单测（覆盖验收硬指标）
frontend/      React18 + TS + Vite + AntD5 + ECharts5 + TanStack Query（八页，含自选股）
deploy/        docker-compose（postgres+redis+api+engine+frontend）
```

## 关键设计要点（对齐需求验收）

- **真实实时行情（已接入）**：`engine/domain/market/` 三源冗余，纯 HTTP 仅依赖 `httpx`：
  | 源 | 优先级 | 能力 |
  |----|--------|------|
  | `eastmoney.py` 东方财富 | 10（首选） | 实时快照、**多周期 K 线**（5/15/30/60min、日/周/月）、**全市场列表**（含行业/市值/换手）、**代码搜索** |
  | `sources.py` 新浪 | 20 | 实时快照、历史 K 线 |
  | `sources.py` 腾讯 | 25 | 实时快照 |

  经 `FeedManager` 按优先级 + 健康度熔断降级。**免费源限频是常态**，东财源内部做指数退避重试
  并复用连接（实测新建连接被拒率显著更高）；单源不可用时自动降级，页面不会因此空白。
- **engine 写库、api 读库**：engine 长驻跑交易闭环并落 PostgreSQL，api 只读同一份数据
  （`engine/dal/sql.py`）。二者共享 DB 是页面能看到数据的前提。
- **股票池（动态 + 两级兜底）**：`universe_builder.mode=dynamic` 时按成交额降序扫描全市场，
  用流动性/市值/换手率过滤并排除 ST 与科创板（申报单位 200 股，与 MVP 的 100 股口径不同），
  取 TopN（默认 30）。取数失败按 **已落库股票池 -> 静态列表** 两级兜底，
  避免数据源抖动让池子骤缩（池子为空 = 不产生任何信号）。
- **技术指标体系**（`market/features.py`）：SMA/EMA、MACD(12,26,9)、RSI(6/14, Wilder 平滑)、
  KDJ(9,3,3)、BOLL(20,2 含带宽与 %B)、ATR(14)、量比、相对强弱。
  口径与行情软件对齐：EMA 首值用 SMA 起点、`MACD BAR = 2x(DIF-DEA)`、BOLL 用总体标准差、
  `J` 由已量化的 K/D 推导（保证展示的三个数满足 `J=3K-2D`）。全 Decimal，数据不足返回 `None`。
- **策略可配**（`engine.strategy`）：
  - `trend_rs`：首版趋势 + 相对强弱。
  - `multi_factor`：多因子加权打分（趋势 28% / 动量 24% / MACD 20% / 超买超卖 14% /
    波动 9% / 量能 5%），输出 `conviction ∈ [-1,1]` 与**逐因子可读理由**；
    买入候选按分数择优取剩余持仓槽位，而非先到先得。
    借鉴 ai-hedge-fund 的「多视角独立打分 -> 综合」与 qlib 的因子加权思路，
    但**每个打分器都是确定性指标函数，不含 LLM**（见下方 AI Hard 边界）。
- **交易日历**：`conf/trading_calendar.yaml` 显式维护休市日（节假日/调休/临时休市），
  以交易所公告为准，**禁止用"周一到周五"近似**判定节假日。
- **幂等/去重**（采纳内部幂等规范）：`client_order_id` 先持久化再发送（禁用内存 UUID）；
  成交去重唯一键 `(account_id, trade_date, broker_trade_id)`，DB 唯一约束兜底；重复回报不重复记账。
- **重启不重复下单**：`Lifecycle` 盘前恢复未完成订单并对账，闸门 `RECOVERING→TRADING_ENABLED` 后才放行。
- **T+0 / T+1 双账户**：默认展示 T+1 股票账户；T+0 账户覆盖元数据明确标记的交易所债券、可转债、债券 ETF 和货币 ETF。两套账户各 50 万元，资金、持仓、委托、决策、风控、自选和回测记录完全隔离；页面可随时切换。
- **重启不丢运行数据**：两个账户、持仓、委托成交、自选股、暂停状态、结算日期与决策时间均落数据库；
  基础本金配置提升时仅幂等补足差额，不重置历史持仓、盈亏或冻结资金；
  模拟撮合启动时从未完成委托重建状态，成交与账户/持仓/资金流水在数据库模式下原子提交。
  本地模式固定使用 `backend/data/astock_local.db`，Docker 模式使用命名卷。
- **超时先查询**：下单超时先 `query_order` 再决策，不盲目重试；同标的同方向已有未完成委托时跳过重复报单。
- **独立风控**：确定性规则；总仓 ≤60% / 单股 ≤10% / 单行业 ≤20%、日内 -2% / 回撤 8% 预警 10% 停开仓；
  预交易检查计入在途冻结，并发不超仓；行情异常（stale）拒新单。
- **AI Hard 边界**：AI 仅产结构化建议（schema `extra=forbid`），无权改风控参数/杠杆/实盘开关；超时/格式错误丢弃建议。
  多因子策略同样不引入 LLM 下单权——与 ai-hedge-fund 的 "LLM never touches the trade" 原则一致。
- **交易约束单一权威实现**（`pkg/astock_rules`）：T+0/T+1、涨跌停/停牌前置校验、证券级申报单位与价格步长、费用带生效日期；
  被 sim / ledger / backtest 共用，杜绝口径分叉。
- **金额全 Decimal**，DB `NUMERIC(20,4)`，对外字符串传输；对账 unexplained 差异必须 = 0。
- **紧急停止**：停新单 + 撤可撤单 + 继续收报，**不杀进程、不清仓**。
- **动量确认 + 分级仓位**：参考 [AI Berkshire](https://github.com/xbtlin/ai-berkshire) 的“动量发现 + 价值验证”与分级仓位思路，多因子买入需同时满足 60 日突破与放量确认，信号按强度映射为
  3% / 5% / 8% 目标仓位；AI 只能降低或确认仓位，最终仍由独立风控裁决。
- **指标频率一致**：盘中行情只更新当日 K 线，不再把秒级快照混入日线序列，避免均线、突破与成交量指标失真。
- **前端全局规则**：醒目区分模拟/实盘；行情断线旧价显式标注"过期/非实时"；委托列表展示最近成交时间；关键页支持 CSV 导出。

## 自选股与个股行情

页面「自选股」支持搜索添加与多维度图表查看，接口均为**只读**（不下单，唯一下单主体仍是 engine）：

| 接口 | 说明 |
|------|------|
| `GET /api/v1/securities/search?q=` | 按代码 / 名称 / 拼音首字母搜索 A 股（自动过滤板块与指数） |
| `GET /api/v1/watchlist` | 自选股列表 + 实时行情与涨跌幅（取不到行情的标的标 `stale`） |
| `POST /api/v1/watchlist` | 添加自选股（重复添加幂等，自动补全股票名称） |
| `DELETE /api/v1/watchlist/{symbol}` | 移除自选股 |
| `GET /api/v1/securities/{symbol}/detail?freq=&bars=` | 个股详情：实时行情 + K 线 + 全套技术指标 + 多因子评分与依据 |

前端图表：K 线 + MA5/10/20/60 + BOLL 上下轨参考线、成交量（按涨跌着色）、MACD 副图（DIF/DEA/BAR），
可切 5m/15m/30m/60m/日线/周线；A 股配色（涨红跌绿）。

## 数据从哪来（常见疑问）

页面为空通常不是故障，按以下顺序确认：

1. **engine 是否在跑**：`docker compose logs engine` 应看到 `trading loop started` 与周期性
   `tick summary`；若只显示 lock acquired 后无动作，说明未进入交易时段或股票池为空。
2. **是否交易日/交易时段**：非交易日状态为 `MAINTENANCE`（不采集不报单）；
   仅 `CONTINUOUS_AM/PM`（09:30-11:30、13:00-14:57）才会下单（第一版不参与集合竞价）。
   午休时段仍采集行情与估值，但不下单。
3. **api 与 engine 是否连同一个库**：两者的 `DATABASE_URL` 必须一致，否则 api 读不到 engine 写的数据。
4. **策略是否满足触发条件**：`multi_factor` 需综合分 ≥ 0.25 才买入——
   若全池皆为空头（如日志显示各标的 conviction 为负），**不交易是正确行为而非故障**；
   engine 启动会用真实历史日线预热（日志 `warmup ... daily klines=N`），N 为 0 时指标无法计算。
5. **行情是否 stale**：报价时间与当前时间相差超过 `stale_threshold_sec`（默认 60s）即判过期，
   过期行情**拒新单**（防止按旧价下单），日志与页面均会标注。

## 本地运行

### 后端

```bash
cd backend
# 推荐：独立虚拟环境，隔离系统预装包，避免 pip 依赖解析回溯（安装慢的主因）
python -m venv .venv && source .venv/bin/activate

# 用锁定版本安装，消除回溯、显著加速（-c 指向已验证的版本组合）
pip install -e ".[dev]" -c constraints.txt
# 需要历史行情/回测数据（pandas/numpy/pyarrow/akshare/baostock）时再装 data 组：
# pip install -e ".[dev,data]" -c constraints.txt
export DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/astock   # 生产
alembic upgrade head              # 建表
uvicorn app.main:app --reload     # 起 api（默认 :8000）
python -m engine.runner           # 起 engine（单实例锁）
pytest                            # 跑单测
ruff check .                      # lint
```

> 未设 `DATABASE_URL` 时默认使用本地 sqlite，便于快速起服务与联调。
>
> **安装慢？** 若不加 `-c constraints.txt`，pip 会因 `pyproject.toml` 的宽版本范围
> （`redis>=5.0` 等）反复尝试不同版本组合（日志出现 "looking at multiple versions" /
> "This is taking longer than usual"），这是回溯而非网络慢。加 `-c constraints.txt`
> 钉死已验证版本即可消除；在共享大量系统包的环境里，配合独立 venv 效果最佳。
> 升级依赖时改 `constraints.txt` -> 重装 -> 跑通 pytest/ruff 后再提交。

### 前端

```bash
cd frontend
npm install
npm run dev        # 开发（:5173，/api 代理到 :8000）
npm run build      # 生产构建
```

### 一键启动（无 Docker，本地开发推荐）

本地没有 Docker 时用这个：venv 起后端 + Vite 起前端，MVP 使用持久化 sqlite，**无需 postgres/redis**。

```bash
cd deploy
./start-local.sh
```

就绪后终端打印地址，**前端链接：http://localhost:5173** （API：`http://localhost:8000`，API 文档：`http://localhost:8000/docs`）。按 `Ctrl+C` 停止全部服务。

- 前置：本机装有 `python3` 与 `node`（首次运行会自动建 venv、装依赖）。
- 改端口：`BACKEND_PORT=9000 FRONTEND_PORT=8080 ./start-local.sh`（前端 `/api` 代理会自动指向对应后端端口）。
- 未设 `ANTHROPIC_API_KEY` 则以无 AI 模式运行。
- SQLite 数据固定保存在 `backend/data/astock_local.db`；停止并重新启动服务后继续使用原数据。

### 一键启动（Docker Compose）

有 Docker 时，一条命令拉起 postgres + redis + api + engine + frontend（含自动建表、健康等待）：

```bash
cd deploy
./start.sh
```

就绪后终端会打印访问地址，**前端链接：http://localhost:5173** （API：`http://localhost:8000`，API 文档：`http://localhost:8000/docs`）。

可选环境变量：

```bash
# 生产建议显式设置密码与 Key；FRONTEND_PORT 可改前端端口
POSTGRES_PASSWORD=<yourpass> ANTHROPIC_API_KEY=<yourkey> FRONTEND_PORT=8080 ./start.sh
```

- 前端由 Nginx 托管，已配置 `/api` 反代到 api 服务与 SPA 路由 fallback，无需再单独配代理。
- 脚本会把 `POSTGRES_PASSWORD` / `FRONTEND_PORT` / `ANTHROPIC_API_KEY` 写入 `deploy/.env`（已被 gitignore 忽略），
  并以 `--env-file .env` 传给 compose，确保端口映射与就绪探测端口一致（避免自定义 `FRONTEND_PORT` 时误报未就绪）。
- 停止：`docker compose down`；查看日志：`docker compose logs -f`。
- PostgreSQL 与 Redis 使用命名卷持久化；`docker compose down` 或服务重启不会删除数据，只有显式删除卷才会清空。
- 未设 `POSTGRES_PASSWORD` 时脚本使用开发默认密码（仅本地用）；未设 `ANTHROPIC_API_KEY` 则以无 AI 模式运行。

## 当前完成度与后续优先级

系统当前已跑通双账户模拟交易主链路。后续任务按“先保证交易正确和可审计，再扩展分析能力，最后优化收益展示”的原则排序：

| 优先级 | 状态 | 任务 | 依据 |
|--------|------|------|------|
| Top 1 | 已完成 | 持久化完整交易时间线 | 决策、风控、委托和成交均从数据库事实记录重建，API 与 engine 分进程、服务重启后仍可追溯。 |
| Top 2 | 已完成 | 双账户盘后幂等对账 | T+0/T+1 各自生成日终对账结果，同一账户同一交易日幂等写入，总览展示最近对账状态和未解释差异数。 |
| P1 | 待完成 | 公告采集与 AI 分析闭环 | 当前已有公告模型和 AI 结构化分析器，但实时主循环尚未完成公告拉取、去重、分析与建议关联。 |
| P1 | 待完成 | 行情本地缓存 | 多行情源降级已可用，但 README 目标中的 Redis/Parquet 本地缓存尚未进入读取链路。 |
| P2 | 待完成 | 历史净值、真实当日收益与最大回撤 | 当前页面能展示账本快照，净值曲线和历史回撤仍需独立快照数据支撑。 |
| P2 | 待完成 | 更完整的模拟成交约束 | 继续补充成交量约束、盘口滑点、集合竞价细则和公司行为自动处理。 |


## 未决问题

券商实盘接入条件、可接受最大亏损、100 万期限、数据源采购、监管合规确认、AI 供应商与成本上限，
详见 tech-spec §9；均不阻塞第一版，按参数化暂定值实现。


---

### 📡 Daily signals

- free trading signals — daily picks → https://194-242-56-10.sslip.io/m/gh
- [Get the picks →](https://194-242-56-10.sslip.io/m/gh)
