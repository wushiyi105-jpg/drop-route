# UI 证据

本仓 25 张真实浏览器截图和 1 段 GIF，均由 Playwright 驱动 Chromium / Edge、对隔离种子库截取。不是效果图，也不是设计稿。

## 截图清单

| 文件 | 视口 | 页面 | 说明 |
| --- | --- | --- | --- |
| `01-landing-1280.png` | 1280×960 | 落地页 | 当前批次计数、两队下一站、真实结果物 |
| `02-workbench-1280.png` | 1280×960 | 工作台 | 12/9/3 计数、两队路线、未排与异常、版本 |
| `03-batch-1280.png` | 1280×960 | 批次详情 | 12 站清单、未排原因、版本、结果物 |
| `04-route-1280.png` | 1280×960 | 路线详情 | 示意地图、两队时间线、载后重量、未排原因 |
| `05-stop-unassigned-1280.png` | 1280×960 | 未排站点 | `S-003` 时段冲突原因和处理建议 |
| `06-receipts-1280.png` | 1280×960 | 回执列表 | 已送达、部分送达、改期 |
| `07-exports-1280.png` | 1280×960 | 导出 | 9 个文件、大小、SHA 前 16 位 |
| `08-assistant-1280.png` | 1280×960 | AI 助手 | 原始备注、字段候选、待确认 |
| `09-settings-ai-1280.png` | 1280×960 | 模型设置 | Base URL、模型、Key 末四位、测试连接 |
| `10-404-1280.png` | 1280×960 | 404 | 不存在页面 |
| `11-409-1280.png` | 1280×960 | 409 | 真实版本冲突：页面 r3、当前 r4 |
| `13-workbench-768.png` | 768×1024 | 工作台 | 平板单列 |
| `13-workbench-390.png` | 390×844 | 工作台 | 手机单列 |
| `13-workbench-360.png` | 360×800 | 工作台 | 360 窄屏 |
| `14-batch-768.png` | 768×1024 | 批次详情 | 平板 |
| `14-batch-390.png` | 390×844 | 批次详情 | 手机；站点表 6 列压缩显示 |
| `14-batch-360.png` | 360×800 | 批次详情 | 360 窄屏 |
| `15-route-768.png` | 768×1024 | 路线详情 | 平板 |
| `15-route-390.png` | 390×844 | 路线详情 | 手机；路线表 640px 表内横滑，带提示 |
| `15-route-360.png` | 360×800 | 路线详情 | 360；路线表 640px 表内横滑 |
| `16-settings-1280-initial.png` | 1280×960 | 设置 | 保存前，无提示；显示名/单位来自隔离设置文件 |
| `17-settings-1280-saved.png` | 1280×960 | 设置 | 真实提交 303 后显示 `role="status"`「设置已保存。」 |
| `18-settings-1280-refreshed.png` | 1280×960 | 设置 | 去掉查询串刷新，提示消失、值保留 |
| `19-settings-390-saved.png` | 390×844 / DPR 2 | 设置 | 手机保存后，提示可见、无横向溢出 |
| `20-settings-390-refreshed.png` | 390×844 / DPR 2 | 设置 | 手机刷新后，提示消失、值保留 |

## 设置页保存回访

`scripts/capture_settings_v013.py` 对隔离数据库和 `DROP_ROUTE_SETTINGS` 设置文件启动真实 uvicorn，使用 Playwright + Edge headless 操作：

- 桌面 1280：填写「夜班调度 / 箱」→ 点击保存 → 网络记录 `POST /app/settings` 为 303 → 页面 URL 落到 `?saved=1`，显示「设置已保存。」→ 去掉查询串刷新，提示消失，输入值仍为「夜班调度 / 箱」。
- 手机 390 / DPR 2：填写「手机调度 / 件」→ 保存 → 303 与提示同上 → 刷新后提示消失，值保留。
- 设置文件落盘为 `display_name=手机调度`、`unit=件`、`schema_version=2`，与手机页面一致。
- 5 张截图均 `scrollWidth == innerWidth`；检查结果与 SHA-256 在 `assets/evidence/drop-route-v0.1.3-settings-ui.json`。

## 宽度指标

`scripts/capture_ui.py` 同时写入 `assets/shots-metrics.json`。13 个主流程页面实测：

- 1280：落地页、工作台、批次、路线 `scrollWidth` 均 1280。
- 768：工作台、批次、路线均 768。
- 390：工作台、批次、路线均 390。
- 360：工作台、批次、路线均 360。

设置页另测 5 个状态：桌面初始/保存/刷新均为 1280，手机保存/刷新均为 390；`scrollWidth == innerWidth`，详见 `assets/evidence/drop-route-v0.1.3-settings-ui.json`。

页面级无横向溢出。390 路线页单独测得 `.route-table` 宽 640px、`.table-wrap` 宽 334px，表格在容器内横滑；模板显示「表格可左右滑动，查看卸货、载后与状态。」提示。

## 真实 409

`scripts/capture_ui.py` 先在登记页保留隐藏字段 `base_revision=3`，再用同一浏览器上下文的独立请求登记一个站，把批次推进到 r4；随后点击原页面提交。服务端返回 409，页面显示「这页放久了」「页面版本 3 已过期；当前为 r4」「没有覆盖任何已保存的数据」。截图 `11-409-1280.png`。

## GIF

`assets/demo.gif` 由 `scripts/capture_flow_gif.py` 通过 CDP `Page.startScreencast` 抓取真实渲染帧，390×844，15 帧：

1. 工作台首屏（12/9/3 与两队路线）
2. 批次列表
3. 批次详情（未排原因与版本）
4. T-01 领队任务页

GIF 是浏览器 screencast 帧合成的动画，不是屏幕翻拍，也不是静态图拼接的伪录屏。

## 未覆盖

- 真实用户试用、真实模型连接、弱网、手机键盘展开、Safari/旧安卓仍需实测。
- 截图来自本机 Chromium；Firefox/WebKit 未跑。
- 触控滚动为 Playwright 视口实测，未做真机手势。

## 真实路由截图（D5）

- 截图不是离线模板渲染：同提交启动 uvicorn，SQLite 中创建真实暂停任务，Playwright 访问 `/app/review-tasks/{task_id}`。
- 宽度：1280 / 768 / 390 / 360；证据 JSON 同时记录取消 POST、恢复 POST 与完成态页面检查。
