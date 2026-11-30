# Drop Route v0.1.2

社区物资派发路线工作台，从 v0.1.1 的「采购配送差异器」重做。

## 本次交付

- 批次 → 站点时段 → 容量排线 → 人工确认 → 领队任务页 → 实送/改期回执 → 可复核导出的完整主流程。
- 种子批次 `DR-261201`：12 站、2 队、9 站已排、3 站未排，已排 855/1450kg，`R-003` 已确认。
- 6 类未排原因：时段冲突、容量不足、单站超载、班次、矩阵缺失、尚未排入当前版本。
- 真实导出 9 个文件，含 CSV/Markdown/JSON/`SHA256SUMS.txt` 与固定时间戳 ZIP。
- 20 张 1280/768/390/360 真实浏览器截图、真实 409、15 帧 390×844 GIF。
- 非 root 运行的 Dockerfile、GHCR 镜像、CI 的 Ruff/mypy/pip-audit/pytest+coverage/空库迁移/导出校验。

## 验证

- `uv run pytest -q --cov=drop_route --cov-report=term-missing --cov-fail-under=70`
- `uv run ruff check .`
- `uv run mypy drop_route`
- `uv run alembic upgrade head`（空库与旧 `records` 库）
- `GET /health` 返回 `version=0.1.2`、`stops=12`、`assigned=9`、`unassigned=3`、`revision=3`

## 已知边界

- 真实模型连接未由开发者 Key 代验；CI 不调用第三方模型。
- 真实用户试用、弱网、手机键盘展开、Safari/旧安卓仍需实测。
- 时长矩阵为本地手录，不接实时导航。

## 产物

- `examples/`：9 个真实导出文件。
- `assets/shots/`：20 张截图；`assets/demo.gif`：真实浏览器轨迹。
- `docs/UI-EVIDENCE.md`：截图、宽度指标、409 与 GIF 的核对说明。
