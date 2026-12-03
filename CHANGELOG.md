## 0.1.6 · 2026-12-03

- R3 并发补证：两条独立 SQLite 连接以同一 revision 同时保存复核备忘录，只一条成功，另一条返回可恢复冲突；数据库保留成功内容。仅测试与证据变更，业务代码不变。
- 版本 0.1.6。

# 变更记录

## 0.1.5 · 2026-12-03

- 按 R2 增加可恢复的 AI 复核任务：每次模型/工具调用成功即写 `records`（kind=`route-task`）检查点；进程退出或请求中断后从第一个未完成调用继续，已完成的工具步骤不重复执行。
- 任务支持暂停恢复、取消、幂等键（批次 id + 路线版本 id）、并发 `version` 条件写、8 次模型调用/15 分钟预算；路线版本变化停在 `stale`，目的地/模型/Key 指纹变化停在 `config_changed`。
- 按 R3 把 `update_review` 改为带 revision 条件的原子 UPDATE，并发保存只允许一个写入者成功，冲突方拿到最新 revision。
- 按 R5 新增「同一决策器因 observation 改变下一步」的行为测试；按 R7 规划轨迹严格限制在 5 步内。
- 按 R8 在确认页和任务页显示本次请求目的地主机与模型名。
- 版本 `0.1.4 → 0.1.5`。

## 0.1.4 · 2026-12-02

- 新增 AI 派发路线复核台：四工具 `route_context`/`pending_stops`/`stop_context`/`dispatch_basis`，最多 5 步规划，首步自动跑上下文工具，处理重复动作/工具失败/非法动作。
- 判断输出风险等级、问题类型、理由、可定位引用和待核实；领域层强制风险下限：未排/未送达/部分送达至少 high，已改期至少 medium，无异常为 none/low。
- 解释以领域层站点统计事实作为首条解释点，模型不改写数字；引用白名单 `summary`/`metric:`/`stop:`/`tool:`，定位不到的来源丢弃并计入待核实。
- 生成可编辑、可保存、可导出的路线处置备忘录；保存 `revision` 乐观锁，旧页 409 保留输入并回填当前版本，支持 Markdown 导出。
- 复核记录复用旧 `records` 表（kind=`route-review`）；新增 `app/ai_review.py`、复核五条 Web 路由、`ai_review.html` 模板与四条复核提示词。
- 新增 `tests/test_ai_review.py` 4 例：上下文隔离排除联系人和领队手机号、未排分支 high 下限与工具链、干净合成批次 none、Web 发起/保存/409/恢复/MD 导出。
- 版本号 0.1.3 → 0.1.4；本地 39/39，coverage 83.23%，ruff/mypy 通过；证据见 `docs/V0.1.4-VERIFICATION.md`。

## 0.1.3 · 2026-12-02

- 设置页 `POST /app/settings` 返回 303 到 `/app/settings?saved=1`；保存后在页面顶部显示 `role="status"` 的「设置已保存。」，去掉查询串刷新后提示消失，显示名与默认单位保留。
- 新增 `DROP_ROUTE_SETTINGS` 环境变量隔离设置文件，截图与本地验证不再写真实 `data/settings.json`。
- 新增 `test_settings_save_banner_and_refresh`，覆盖 303、`?saved=1`、`role="status"`、刷新后提示消失且值保留；测试 35/35。
- 新增 5 张同提交 Edge 截图：1280 初始/保存/刷新、390 保存/刷新；设置文件与页面值一致，页面级无横向溢出。
- 业务规则、种子、导出和 v0.1.2 的 20 张主流程截图不变。

## 0.1.2 · 2026-12-01

- 从 v0.1.1 的「采购配送差异器」重做为社区物资派发路线工作台：批次 → 站点时段 → 容量排线 → 人工确认 → 领队任务页 → 实送/改期回执 → 可复核导出。
- 新增 12 站、2 队、3 条回执的种子批次 `DR-261201`；当前 `R-003` 已确认，9 站已排、3 站未排，已排 855/1450kg。
- 新增纯函数排线 `domain/route.py`：时段、班次、容量、单站上限、旅行时长矩阵、`priority`/`window` 策略和 6 类未排原因。
- 新增 `batches`、`teams`、`stops`、`route_revisions`、`route_stops`、`route_unassigned`、`delivery_receipts`、`activity_log`、`assistant_drafts` 表；保留旧 `records` 和 `/legacy`。
- 新增工作台、批次、站点、路线、领队、回执、导出、AI、设置、个人、帮助、404/409/400 页面；1280/900/700/430 响应式。
- 新增真实导出：路线 CSV/Markdown、领队单、回执 CSV、`check.json`、批次清单、`SHA256SUMS.txt` 和固定顺序/时间戳 ZIP。
- 新增 AI 字段候选：手机号/邮箱本地脱敏、字段白名单、每条待确认；Key 仍以 Fernet 密文本机保存。
- 修复旧页面 `base_revision=0` 被当成“不校验”的问题；所有写操作直接传 revision，旧页面返回 409。
- 修正 `S-003` 的未排文案为「最早 10:19 开始卸货、10:31 完成，晚于截止 10:30」。
- 新增 `unplanned` 未排原因：新登记但尚未排入当前版本的站点会明确显示「尚未排入当前版本」。
- 路线 CSV 增加 `contact` 掩码列；批量页新增未排站点与原因区。
- 新增非 root 运行的 Dockerfile、GHCR 推送、Release 证据包、mypy/pip-audit/coverage CI 和旧 `records` 库迁移测试。
- 真实浏览器证据：20 张 1280/768/390/360 截图、真实 409、15 帧 390×844 GIF；四宽度 `scrollWidth == innerWidth`。
- 边界：真实模型连接、真实用户试用、Safari/旧安卓、弱网仍需实测；本轮未调用真实模型 Key。

## 0.1.1 · 2026-11-29

- 新增独立模型设置页 `/app/settings/ai`：OpenAI 兼容 Base URL、模型名、Key；Key 以 Fernet 密文本机保存，页面只显示末四位。
- 保存配置不请求模型；测试连接才发一次最小请求，失败码进页面。
- AI 助手改为真实模型适配器：只提出字段候选，每条标“待确认”；无模型/超时/JSON 错误保留原文，不再用本地规则假装 AI。
- 工作台顶部显示最近处理摘要，并加入“让 AI 帮我填”入口。
- CI 使用 `set -o pipefail`，pytest 失败码不被 `tee` 吞掉；同提交 JUnit 写入 job summary 和公开日志。
- 边界：真实模型连接与真实用户试用仍需你用自己的 Key/真实任务验证；不以开发者 Key 代验。

## 0.1.0 · 2026-11-28

- 首个可运行版本：配送路线主流程、Web 工作台、CLI、SQLite 持久化与导出。
- 样例：2 站未排。
