# AGENTS

本仓遵守 `docs/PRODUCT_STANDARD.md`（《新项目立项与商用交付标准 v1.3》）。

- 业务规则只在 `domain/` 的纯函数；排线、容量、时段和未排原因不得写进模板或路由。
- Web、CLI、导出共用 `app/service.py` 的同一份当前版本；导出不得从页面反推数据。
- 所有写操作带 `base_revision`；旧页面提交返回 409，不静默覆盖。
- 联系方式在页面和 CSV/Markdown 只显示掩码；完整联系方式不进入 AI 请求。
- 助手只给字段草稿，用户确认后走原表单；不把模型输出直接写正式记录。
- 第三方参考只记思路，不复制代码、历史或整套界面。
- 提交前：`uv run ruff check .`、`uv run mypy drop_route`、`uv run pytest`、`uv run alembic upgrade head`。
- 证据：`scripts/capture_ui.py` 生成桌面/手机截图和 metrics；`scripts/capture_flow_gif.py` 生成 390×844 GIF。截图必须来自当前提交，不得用效果图。
