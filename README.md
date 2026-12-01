# Drop Route

**配送路线。把收货点、时段和队伍载重排成今天能走的路线；装不下、时段冲突或单站超载的站不硬塞，写明原因交给调度改期。**

Drop Route 只处理一个明确时刻：这一队今天先到哪站、几点到、车上还剩多少。输入是社区物资批次的真实站点清单，输出是路线单、领队任务页、回执表和可复核的批次包。

## 这次交付的真实样例

当前种子库是一份虚构的城南仓冬季物资批次，页面、CLI、`examples/` 和健康检查使用同一份数据库结果，不是截图倒推：

- **批次** `B-001`，编码 `DR-261201`，名称「冬季物资第 12 批」，发车日 `2026-12-01`，发车仓「城南仓」。
- **12 个收货点**：从 `S-001` 晨光里社区到 `S-012` 桂花苑，每个站有时段、需求公斤数、优先级、联系人掩码和交付提示。
- **2 支队伍**：`T-01 河东队` 面包车 480kg，08:00–13:30；`T-02 河西队` 厢式车 420kg，09:00–16:30。
- **路线结果**：9 站已排、3 站未排；已排 855kg，总需求 1450kg。当前已确认版本 `R-003`，`R-002` 是已替代版本。
  - `T-01`：`S-011 柳树街` → `S-001 晨光里社区` → `S-002 梧桐巷服务站` → `S-004 北站公寓` → `S-006 南园托老所`，450/480kg。
  - `T-02`：`S-008 西岭新村` → `S-005 新桥菜市` → `S-009 东门驿站` → `S-010 江湾小学`，405/420kg。
- **3 站未排且原因不同**：`S-003` 时段冲突（最早 10:19 开始卸货、10:31 完成，晚于截止 10:30）、`S-007` 容量不足（剩余 35kg 两车都装不下）、`S-012` 单站 490kg 超过最大单车 480kg。
- **3 条种子回执**：`S-001` 已送达 110kg；`S-002` 部分送达 80/90kg，短少 10kg；`S-004` 改期到 `2026-12-02 09:00–11:00`。页面状态因此是已送达 1、部分送达 1、待送 6、已改期 1、未排 3。

## 跑起来

```powershell
uv sync --locked --default-index https://pypi.org/simple
uv run python -m drop_route seed --reset
uv run python -m drop_route web --port 8000
```

打开 `http://127.0.0.1:8000`。

- 数据库默认 `data/drop-route.db`，环境变量 `DROP_ROUTE_DB` 可覆盖。
- 种子 `data/seed.json`；时长矩阵 `data/travel_matrix.csv`，169 行，本地手录，不是实时导航。
- 健康检查 `GET /health` 返回版本、站点、已排、未排、回执和当前 revision。
- 旧库只有 `records` 表时，`init_db()` 会先 `stamp 0001` 再升级到 `0002`，旧记录保留。

其他命令：

```powershell
uv run python -m drop_route summary
uv run python -m drop_route doctor
uv run python -m drop_route export --out examples
uv run python -m drop_route seed --reset
uv run python -m drop_route demo
```

`seed --reset` 会清空业务表并重建样例，只用于本地演示；不要对真实批次执行。

## 一条完整路径

1. **看今天** `/app`：顶部先看批次摘要和 12/9/3 计数；每个队卡显示下一站、到站/离站、载重和当天路线；下方「未排与异常」把时段冲突、容量不足、单站超载和回执异常放在同一处。
2. **登记站点** `/app/batches/B-001/stops/new`：名称、地址、时段、公斤数、优先级、联系人、交付提示。提交时校验时段顺序、重量上限、重复和缺失项；校验失败返回具体字段，不落库。
3. **排线** `/app/batches/B-001/plan`：可选「高优先先排」或「最早截止先排」，只生成新版本，不覆盖已确认版本；每次写操作带 `base_revision`，旧页面提交返回 409。
4. **确认路线** `/app/routes/R-003`：看两队时间线、示意路线图、载后重量和未排原因；确认后版本变为 `confirmed`，领队页只读当前确认版本。
5. **领队任务页** `/app/teams/T-01`：手机上按站顺序显示下一站、时段、地址、联系人掩码和交付提示；可打印，打印时隐藏交互。
6. **登记实送或改期** `/app/stops/S-001/receipt`、`/app/stops/S-004/reschedule`：实送、部分送达、未送达、改期分别记录；部分送达必须填实送公斤数，改期必须填新时段。回执追加到历史，不覆盖旧记录。
7. **导出** `/app/exports`：下载路线单 CSV/Markdown、领队单、回执 CSV、`check.json`、批次清单、`SHA256SUMS.txt` 和固定顺序/时间戳的 ZIP；导出只读当前已确认版本。

## 真实产物

`examples/` 由当前种子库真实导出：

```text
examples/
  route-plan.csv          9 已排 + 3 未排，15 列，含联系人掩码和未排原因
  route-plan.md           路线说明、两队时间线、未排原因
  receipts.csv            3 条回执
  team-T-01.md            T-01 领队单
  team-T-02.md            T-02 领队单
  check.json              版本、计数、状态分布、未排原因和快照时间
  batch-manifest.json     批次、版本、文件清单和路线依据
  SHA256SUMS.txt          7 个内容文件的 SHA-256
  route-pack.zip          固定顺序与时间戳的批次包
```

`check.json` 的当前结果是：`stops=12`、`teams=2`、`assigned=9`、`unassigned=3`、`total_demand_kg=1450`、`assigned_kg=855`，状态 `delivered=1 / partial=1 / planned=6 / rescheduled=1 / unassigned=3`。

## 排线规则与边界

- 纯函数在 `drop_route/domain/route.py`：解析 `HH:MM`、判断班次、时段、容量、单站上限和旅行时长；Web、CLI 和导出共用同一结果。
- 每站服务 12 分钟；出车前装车 10 分钟；路线按 `priority` 或 `window` 策略排序，再用本地时长矩阵计算到站和离站。
- 未排原因只有 `window`、`capacity`、`oversize`、`shift`、`matrix` 和 `unplanned`，每个原因都有中文说明和处理建议，不把装不下的站硬塞进路线。
- 容量按队伍 `capacity_kg` 和已排站点累计计算；单站超过最大单车容量直接标 `oversize`，不尝试拆单。
- 联系方式在页面、路线单和回执里只显示掩码；完整联系方式不进入 CSV/Markdown，也不进入 AI 请求。
- 时长矩阵是本地手录的站点间分钟数，不是实时导航；换城市或换路线要重新维护矩阵。

## AI 助手

`/app/assistant` 把配送备注整理成字段候选：站点名、地址、时段、重量、优先级、联系人、交付提示和备注。输入先在本地用正则脱敏手机号和邮箱，输出再过一遍白名单和脱敏；每条候选标「待确认」，不会直接改正式路线。

模型接入在 `/app/settings/ai`：OpenAI 兼容 `/chat/completions`，保存只保存配置，不请求模型；「测试连接」才发一次最小请求。Key 使用 Fernet 密文本机保存，页面只显示末四位。未配置、鉴权失败、限流、超时、空内容或 JSON 协议错误都有明确状态，用户可手填继续；不会用本地规则假装 AI 成功。CI 不调用第三方模型，真实模型连接需要你用自己的 Key 主动验证。

## 工程

FastAPI + Jinja + SQLite + SQLAlchemy + Alembic + Pydantic + Typer，Python ≥3.10。

```text
drop_route/domain/     排线、容量/时段/原因、站点校验纯函数
drop_route/app/        工作台、路线详情、领队页、回执、导出、AI 草稿
drop_route/ports/      ModelClient 与旧存储协议
drop_route/adapters/   SQLAlchemy 模型、SQLite、OpenAI 兼容客户端
drop_route/iface/      FastAPI 路由、产品配置、Fernet 设置存储
```

本地检查：

```powershell
uv run ruff check .
uv run mypy drop_route
uv run pip-audit
uv run pytest --cov=drop_route --cov-report=term-missing
uv run alembic upgrade head
uv run python -m drop_route doctor
```

CI 在 Python 3.10 / 3.12 上跑锁依赖、Ruff、mypy、pip-audit、pytest + coverage（≥70%）、空库迁移、种子和真实导出检查；tag 时构建 GHCR 镜像并发布 Release 资产。

## 已知边界

- 本地单机版，无多用户登录、角色权限或签名审计；多人部署前必须补身份与权限层。
- 真实模型连接未由开发者 Key 代验；真实用户试用、弱网、手机键盘展开和 Safari/旧安卓仍需实测。
- 时长矩阵是手工维护的静态数据，不接地图服务，也不处理实时路况。
- 导出只读当前已确认版本；重排会新建版本，旧版本保留用于对照。
- 图片、语音、Excel 导入不在本版范围；当前入口是站点表单和旧版 CSV 兼容页。

## 界面证据

以下为本机实跑、Playwright + Chromium 无头截图的真实页面，不是效果图：

![今天的工作台 1280](assets/shots/02-workbench-1280.png)

![批次与未排原因 1280](assets/shots/03-batch-1280.png)

![领队路线 390](assets/shots/15-route-390.png)

![设置保存成功 1280](assets/shots/17-settings-1280-saved.png)

![手机设置保存 390](assets/shots/19-settings-390-saved.png)

- 25 张截图覆盖落地页、工作台、批次、路线、未排站点、回执、导出、AI 助手、模型设置、404、真实 409，以及 768/390/360 三种宽度和设置页保存/刷新。
- 设置页：`POST /app/settings` 303 到 `?saved=1`，`role="status"` 显示「设置已保存。」；去查询串刷新后提示消失、显示名/单位保留。桌面 1280 与手机 390 均有保存、刷新截图，详见 `assets/evidence/drop-route-v0.1.3-settings-ui.json`。
- 1280 / 768 / 390 / 360 的 `scrollWidth` 均等于 `innerWidth`，页面无横向溢出；路线表在 390/360 下是表内横滑（表宽 640、容器 334），旁边有「表格可左右滑动」提示。指标见 `assets/shots-metrics.json`。
- 真实 409 由同一页面保留 revision 3、另一个请求先推进到 r4，再由旧页面提交触发；页面显示「这页放久了」和当前 r4，不覆盖任何数据。
- `assets/demo.gif` 是 390×844 的真实浏览器轨迹：工作台 → 批次 → 批次详情 → T-01 领队页，共 15 帧。
- 截图和 GIF 均由 `scripts/capture_ui.py` / `scripts/capture_flow_gif.py` 对当前提交生成；Playwright 依赖只用于本地证据，不进入运行时依赖。

## 作者

大钊 · GitHub [@wushiyi105-jpg](https://github.com/wushiyi105-jpg) · 17382987315

## 许可

MIT。
