# Drop Route v0.1.4

在 v0.1.3 的社区物资派发路线工作台上，补 AI 派发路线复核台（判断/解释/处置备忘录/有限规划）；业务规则、种子、导出和既有主流程不变。

## 本次补件

- 四工具 `route_context`/`pending_stops`/`stop_context`/`dispatch_basis`，最多 5 步，首步自动跑上下文工具。
- 判断风险下限：未排/未送达/部分送达至少 high，已改期至少 medium，无异常为 none/low；引用白名单 `summary`/`metric:`/`stop:`/`tool:`。
- 备忘录可编辑、保存（`revision` 乐观锁，409 保留输入回填当前版本）、导出 Markdown。
- 新增 `tests/test_ai_review.py` 4 例；本地 39/39，coverage 83.23%。

## 验证结果

- `uv run ruff check .` 通过；`uv run mypy drop_route` 0 问题。
- `uv run pytest --cov=drop_route --cov-fail-under=70`：39/39，coverage 83.23%。
- `uv run python -m drop_route doctor`：`version=0.1.4 status=ok`。
- 证据与截图核对见 `docs/V0.1.4-VERIFICATION.md`。

## 继承 v0.1.3

- 设置页保存状态、`DROP_ROUTE_SETTINGS` 隔离设置文件。
- 批次 → 站点时段 → 容量排线 → 人工确认 → 领队任务页 → 实送/改期回执 → 可复核导出的完整主流程。
- 种子批次 `DR-261201`：12 站、2 队、9 站已排、3 站未排，已排 855/1450kg，`R-003` 已确认。

## 已知边界

- 本地桩只证明协议与业务集成；真实模型连接未由开发者 Key 代验。
- 真实用户试用、弱网、手机键盘展开、Safari/旧安卓仍需实测。
- 截图来自本机 Playwright Chromium，不是 CI 产物。

## 产物

- `docs/AI_CAPABILITIES.md`：四能力与数据边界说明。
- `docs/V0.1.4-VERIFICATION.md`：本地验证、UI 证据与 CI 待回填段。
- `assets/evidence/drop-route-v0.1.4-review-ui.json`：复核截图检查结果与 SHA-256。

---

# Drop Route v0.1.3

在 v0.1.2 的社区物资派发路线工作台上，补设置页的可见保存状态与手机保存/刷新证据；业务规则、种子、导出和主流程不变。

## 本次补件

- 设置页 `POST /app/settings` 返回 303 到 `/app/settings?saved=1`。
- 保存成功后页面顶部显示 `role="status"` 的「设置已保存。」；去掉查询串刷新后提示消失，显示名与默认单位保留。
- 新增 `DROP_ROUTE_SETTINGS` 环境变量，截图和本地验证使用隔离设置文件，不写真实 `data/settings.json`。
- 新增 `test_settings_save_banner_and_refresh`，覆盖 303、`?saved=1`、`role="status"`、刷新后提示消失且值保留。
- 5 张同提交 Edge 截图：桌面 1280 初始/保存/刷新，手机 390 保存/刷新；设置文件与页面值一致，页面级无横向溢出。

## 验证结果

- `uv run pytest`：35/35，coverage 80% 以上。
- `uv run ruff check .` 通过。
- `uv run mypy drop_route`：0 问题。
- `uv run alembic upgrade head`：空库 `0001→0002`；旧 `records` 库升级后记录保留。
- `uv run python -m drop_route export`：9 个真实导出文件，主样例与岗位单可打开。
- `GET /health` 返回 `version=0.1.3`、`stops=12`、`assigned=9`、`unassigned=3`、`revision=3`。

## 继承 v0.1.2

- 批次 → 站点时段 → 容量排线 → 人工确认 → 领队任务页 → 实送/改期回执 → 可复核导出的完整主流程。
- 种子批次 `DR-261201`：12 站、2 队、9 站已排、3 站未排，已排 855/1450kg，`R-003` 已确认。
- 6 类未排原因：时段冲突、容量不足、单站超载、班次、矩阵缺失、尚未排入当前版本。
- 真实导出 9 个文件，含 CSV/Markdown/JSON/`SHA256SUMS.txt` 与固定时间戳 ZIP。
- 20 张 1280/768/390/360 主流程截图、真实 409、15 帧 390×844 GIF。
- 非 root 运行的 Dockerfile、GHCR 镜像、CI 的 Ruff/mypy/pip-audit/pytest+coverage/空库迁移/导出校验。

## 已知边界

- 真实模型连接未由开发者 Key 代验；CI 不调用第三方模型。
- 真实用户试用、弱网、手机键盘展开、Safari/旧安卓仍需实测。
- 时长矩阵为本地手录，不接实时导航。
- 截图来自本机 Edge/Playwright，不是 CI 产物。

## 产物

- `examples/`：9 个真实导出文件。
- `assets/shots/`：20 张主流程截图 + 5 张设置页补件截图；`assets/demo.gif`：真实浏览器轨迹。
- `docs/UI-EVIDENCE.md`：截图、宽度指标、409、GIF 与设置页保存回访的核对说明。
- `assets/evidence/drop-route-v0.1.3-settings-ui.json`：5 张设置页截图的检查结果与 SHA-256。
