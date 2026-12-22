# Tidewatch

Tidewatch 是一款面向个人投资者的 A 股持仓和行情监控工具。你可以在首页查看持仓盈亏和股息，在监控看板跟踪估值与趋势，用做T助手参考分时支撑与阻力，用选股中心按策略筛选股票，再用基本面分析和交易复盘记录自己的判断。

基于 Python 3.13、FastAPI、PostgreSQL 和 Jinja2 构建。页面由服务端渲染，无需单独启动前端项目。

## 快速开始

准备好 **Python 3.13、uv 和 PostgreSQL**。以下命令在仓库根目录执行，数据库示例使用本机 PostgreSQL 的 `postgres` 用户。

### 1. 安装依赖

```bash
uv sync --python 3.13
```

依赖声明见 [pyproject.toml](pyproject.toml)。首次安装需要联网。若锁文件与依赖声明不同步，`uv sync` 会更新 `uv.lock`。

### 2. 配置数据库连接

复制 [.env.example](.env.example) 为 `.env`。已有配置时跳过复制，避免覆盖密码和密钥。

```bash
# Git Bash / macOS / Linux
cp -n .env.example .env
```

```powershell
# Windows PowerShell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

编辑 `.env`，填写实际连接信息。未使用的可选密钥请留空，不要将 `.env` 提交到仓库。

```dotenv
PG_HOST=localhost
PG_PORT=5432
PG_DATABASE=tidewatch
PG_USER=postgres
PG_PASSWORD=替换为数据库密码
```

### 3. 初始化新数据库

确认 PostgreSQL 已启动，且 `createdb`、`psql` 可用。如果上一步修改了连接信息，请同步调整命令参数。

```bash
createdb -h localhost -p 5432 -U postgres tidewatch
psql -h localhost -p 5432 -U postgres -d tidewatch -v ON_ERROR_STOP=1 -f sql/init_postgres.sql
```

[初始化脚本](sql/init_postgres.sql)会创建表、索引、约束、外键和触发器，并写入**示例持仓和监控股票**。已有数据库请先备份，不要重复导入示例数据。

如果数据库是按旧版脚本初始化的，请在备份后执行重构迁移脚本（无需再单独执行 001）：

```bash
psql -h localhost -p 5432 -U postgres -d tidewatch -v ON_ERROR_STOP=1 -f sql/migrations/002_schema_refactor.sql
```

[002 迁移脚本](sql/migrations/002_schema_refactor.sql)已包含 001 的类型升级，会统一数值精度与 `DATE` 日期类型、规范化股票代码、补齐约束和外键、统一时间戳更新触发器，并删除旧视图与未使用的遗留表（`custom_portfolios`、`custom_portfolio_holdings`、`prompt_assets`、`xueqiu_cubes` 等）。升级记录会写入 `schema_migrations`，执行后内置 K 线更新与监控缓存可正常写入。请勿在新库上重复执行迁移脚本。

### 4. 启动服务

```bash
uv run python app.py
```

已激活项目虚拟环境时也可以执行 `python app.py`。打开 [首页](http://127.0.0.1:5000/) 或 [API 文档](http://127.0.0.1:5000/docs)。首次使用建议先进入「数据管理」核对示例持仓；K 线会在服务启动时及每天 15:05 自动更新。

> 默认仅监听 `127.0.0.1:5000`，并在未配置认证时拒绝非本机访问。需要从其他设备访问时，请在 `.env` 中设置 `TIDEWATCH_HOST`（如 `0.0.0.0`），并同时配置 `TIDEWATCH_AUTH_USERNAME` 和 `TIDEWATCH_AUTH_PASSWORD` 启用 HTTP Basic Auth。写操作会校验同源请求，避免跨站请求伪造。

## 页面与功能

| 导航 | 地址 | 用途 |
| --- | --- | --- |
| 首页 | `/` | 浏览五项持仓指标、重点股票和持仓预览 |
| 监控 | `/monitor` | 筛选买入机会、持仓或风险股票，查看估值、均线、趋势、周期和评分 |
| 做T | `/t-trade` | 基于持仓股 5/15/30/60 分钟 K 线与 EMA8/13、EMA144/166 双隧道，给出正T低吸、高抛和前期低点回踩参考 |
| 选股 | `/screener` | 按 MACD（金叉启动、多头延续）或量价关系（放量突破、缩量回踩）在持仓 + 监控或全市场活跃样本中选股 |
| 工具 | `/tools` | 按股数加权计算买入成本，按日期导出 CSV 或 Excel 格式的 K 线 |
| 基本面 | `/analysis` | 基于财务摘要、估值与分红创建并查看基本面研究报告 |
| 复盘 | `/recaps` | 新建、编辑和回顾交易记录 |
| 学习 | `/learn` | 阅读 [learn](learn/) 目录中的 Markdown 文章 |
| 数据管理 | `/admin` | 维护持仓、监控股票和股票列表 |

全站使用[共享导航](templates/_navigation.html)，手机端点击右上角菜单切换页面。首页持仓预览中，盈利显示红色，亏损显示绿色，持平显示灰色。

## 首页指标怎么算

| 指标 | 计算方法 |
| --- | --- |
| 总市值 | 各股票现价 × 持股数，再求和 |
| 累计盈亏 | 各股票（现价 − 持仓成本价）× 持股数，再求和。仅反映当前持仓的浮动盈亏 |
| 近 12 个月股息 | 各股票近 12 个月每股税前现金分红 × 当前持股数，再求和 |
| 股息率 | 近 12 个月股息 ÷ 总市值 × 100% |
| 成本股息率 | 近 12 个月股息 ÷ 持仓总成本 × 100% |

例如，持有 1,000 股，成本价 10 元、现价 12 元，过去 12 个月每股派息 0.60 元，则估算股息为 600 元，股息率为 5%，成本股息率为 6%。

- 分红按除息日统计，只计入已实施的现金分红。按当前股数测算的金额可能与账户实际到账金额不同。
- 分红明细不完整时，首页会提示数据缺失。持仓总成本不大于零时不显示成本股息率。
- 获取不到现价时，持仓估值会暂用成本价。排查异常盈亏时请同时检查行情日志。

## 数据来源与更新

| 数据 | 获取方式 |
| --- | --- |
| 持仓报价 | 有密钥时优先请求配置的快照服务，随后依次尝试同花顺网页行情、腾讯批量行情和 AKShare 东方财富快照 |
| 历史 K 线 | [同花顺前复权日线](services/ths_market.py)，失败时回退腾讯 |
| 分时 K 线 | [腾讯分时接口](services/market_data.py)，支持 5/15/30/60 分钟，用于做T双隧道与前期低点分析 |
| 选股日线与活跃榜 | 日线通过腾讯前复权接口获取；全市场活跃样本优先使用新浪成交额排行，失败时回退东方财富 |
| 现金分红 | [同花顺分红明细](services/dividends.py)，按小时缓存 |
| EPS 预测 | 通过 AKShare 获取同花顺盈利预测 |
| A 股列表 | 优先使用 AKShare 股票代码表，失败时回退东方财富行情列表 |
| 基本面分析 | [基本面分析服务](services/fundamental_analysis_service.py) 通过 AKShare 获取同花顺财务摘要，结合实时行情、EPS 预测、现金分红和监控估值区间 |

**自动同步**由[首页快照服务](api/dashboard_routes.py)和[监控接口](api/monitor_routes.py)配合页面脚本实现。打开首页或监控看板时先展示缓存数据，随后立即请求最新数据，并约每 15 秒自动同步一次；标签页切回前台时会立刻同步，后台时暂停轮询。刷新请求携带 `refresh=true`，会跳过首页快照复用、监控数据新鲜度缓存和持仓报价缓存，通过腾讯批量行情更新现价，并复用缓存的 EMA（K 线更新完成后会自动清理）。更新失败时，首页继续返回上次成功快照并标记 `stale`，没有可用快照时返回 503。K 线由后台任务在服务启动时及每天 15:05 自动更新，更新完成后会自动清理监控缓存。

**监控规则**由[监控服务](services/monitor_service.py)和[评分服务](services/monitor_scoring_service.py)实现。估值参考 EPS 预测与配置的市盈率区间，技术状态参考 EMA144 和 EMA188，趋势按相应周期的均线排列判断。动作标签综合估值、技术状态、趋势和是否持仓，统一映射为「分批买入 / 关注 / 持有 / 观望 / 回避」。外部数据可能延迟或缺失，评分和动作标签仅供研究参考。

**做T助手**由[做T服务](services/t_trade_service.py)实现，仅做正T（先低吸、后高抛），不提供反T。快隧道 EMA8/EMA13 作为低吸参考区，长隧道 EMA144/EMA166 位于现价上方时作为高抛阻力区、位于下方时作为支撑；同时识别近期前期低点及回踩企稳、回踩中、失守等状态。页面默认扫描持仓的 5 分钟周期，点击持仓或周期可切换 15/30/60 分钟隧道图与多周期矩阵，打开后约每 30 秒自动同步。

**选股中心**由[选股服务](services/screener_service.py)实现。MACD 策略使用标准 MACD(12, 26, 9)，提供「金叉启动」和「多头延续」；量价关系提供「放量突破」和「缩量回踩」。股票池支持「持仓 + 监控」（优先读取本地日线，缺失时联网补齐）与「全市场活跃」（按成交额取前 60 只活跃样本，排行失败时自动回退到持仓 + 监控并提示）。页面约每 60 秒自动同步，结果与活跃榜分别短时缓存。

## 运行配置

以下选项可写入 `.env`，修改后重启服务。定时任务按调度器时区执行。

| 变量 | 作用 |
| --- | --- |
| `TIDEWATCH_HOST` | `python app.py` 的监听地址，默认 `127.0.0.1`；未启用认证时不允许监听非本机地址 |
| `TIDEWATCH_PORT` | `python app.py` 的监听端口，默认 `5000` |
| `TIDEWATCH_RELOAD` | 默认 `true`。保存 Python 源码后自动重载，部署时建议关闭 |
| `TIDEWATCH_AUTH_USERNAME`、`TIDEWATCH_AUTH_PASSWORD` | 两项均非空时启用 HTTP Basic Auth；未启用时仅允许本机访问 |
| `CORS_ORIGINS` | 跨域来源白名单，逗号分隔，默认留空（仅同源） |
| `AUTO_UPDATE_KLINE` | 启动时及每天 15:05 更新 K 线 |
| `UPDATE_ALL_STOCKS` | 设为 `true` 时更新全市场 K 线，首次运行建议保留 `false` |
| `KLINE_UPDATE_CONCURRENT` | K 线请求并发数，超时或限流时可调低 |
| `AUTO_UPDATE_STOCK_LIST` | 每天 12:00 更新股票列表 |
| `HITHINK_FINANCE_API_KEY` | 可选报价服务密钥，未配置时跳过该服务 |
| `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL`、`OPENAI_API_STYLE` | 生成基本面分析报告时使用的模型接口配置 |
| `OPENAI_MAX_TOKENS`、`OPENAI_TIMEOUT_SECONDS`、`OPENAI_MAX_ATTEMPTS` | 分析模型单次输出上限（默认 `4096`）、请求超时秒数（默认 `60`）和尝试次数（默认 `2`） |
| `TIDEWATCH_LOG_FILE` | 可选日志文件路径，写入循环轮转的 UTF-8 文件（单文件上限 5MB，保留 3 份） |
| `SPOT_TIMEOUT_SECONDS`、`SPOT_FAILURE_TTL_SECONDS` | 行情快照单次超时（默认 `10` 秒）与失败后退避时长（默认 `60` 秒） |
| `QUOTE_HTTP_TIMEOUT_SECONDS`、`QUOTE_TOTAL_TIMEOUT_SECONDS`、`QUOTE_FAILURE_TTL_SECONDS` | 单只报价 HTTP 超时（默认 `5` 秒）、报价总超时（默认 `12` 秒）与失败后退避时长（默认 `30` 秒） |
| `QUOTE_BATCH_TIMEOUT_SECONDS`、`QUOTE_BATCH_CACHE_TTL_SECONDS` | 腾讯批量行情请求超时（默认 `5` 秒）与短时行情缓存（默认 `3` 秒） |
| `INTRADAY_HTTP_TIMEOUT_SECONDS`、`INTRADAY_CACHE_TTL_SECONDS` | 分时 K 线请求超时（默认 `8` 秒）与缓存时长（默认 `25` 秒） |
| `DAILY_HTTP_TIMEOUT_SECONDS`、`DAILY_BAR_CACHE_SECONDS` | 选股日线请求超时（默认 `8` 秒）与缓存时长（默认 `1800` 秒） |
| `MARKET_RANK_HTTP_TIMEOUT_SECONDS`、`MARKET_RANK_CACHE_SECONDS` | 全市场活跃榜请求超时（默认 `8` 秒）与缓存时长（默认 `300` 秒） |
| `EPS_TIMEOUT_SECONDS`、`EPS_FAILURE_TTL_SECONDS` | EPS 预测获取超时（默认 `8` 秒）与失败后退避时长（默认 `600` 秒） |
| `DIVIDEND_FAILURE_TTL_SECONDS` | 分红明细获取失败后的退避时长（默认 `3600` 秒） |
| `FUNDAMENTAL_TIMEOUT_SECONDS` | 基本面分析获取财务摘要的超时秒数（默认 `20` 秒） |

价格相关数值统一校验为正数且拒绝 NaN/Infinity。外部行情请求会遵循系统代理环境变量；失败后在退避时间内快速跳过重复请求，避免页面被外部接口拖慢。

修改 HTML、CSS 或 JavaScript 后刷新浏览器即可。Python 自动重载会中断正在执行的任务，并重新执行启动任务。开发期间可将 `AUTO_UPDATE_KLINE` 设为 `false`，避免频繁触发更新。

## 常见问题

- **提示 WinError 10048**：端口已被占用。先访问 [localhost:5000](http://localhost:5000/) 检查是否已有实例运行。可在原终端按 Ctrl+C 停止旧实例，或修改 `TIDEWATCH_PORT`。
- **页面能打开但没有持仓**：检查启动日志中的数据库连接状态、`PG_*` 配置及初始化脚本执行结果。数据库不可用时服务仍可能以降级模式启动。
- **基本面分析生成失败**：先确认股票代码有效、同花顺财务摘要可访问且模型配置完整；行情、EPS 预测或分红缺失时报告仍可生成，但对应估值和股息部分会标注数据不足。
- **复盘上传的图片保存在哪里**：图片写入 `static/uploads/recaps/`，该运行目录已加入 `.gitignore`，备份或迁移时请单独保留。

## 开发与测试

开发依赖（`pytest`、`pytest-asyncio`、`httpx`）声明在 `pyproject.toml` 的 `dev` 分组中，`uv sync` 会默认安装。测试不需要连接 PostgreSQL：

```bash
uv run pytest tests
```

部署时如不需要测试依赖，可使用 `uv sync --no-dev`。

页面使用的 Bootstrap 和 marked 已放在 `static/vendor/`，不依赖外部 CDN。

| 目录 | 内容 |
| --- | --- |
| [api](api/) | [路由注册](api/router_registry.py)与请求处理 |
| [services](services/) | 行情、估值、持仓、分析和任务调度 |
| [repositories](repositories/) | PostgreSQL 数据访问 |
| [models](models/) / [schemas](schemas/) | 数据模型和接口参数 |
| [templates](templates/) / [static](static/) | Jinja2 页面、样式和浏览器脚本 |
| [utils](utils/) | 数据库连接、日志和开发服务器 |
| [tests](tests/) | 接口、行情、分红、收益率和缓存测试 |
