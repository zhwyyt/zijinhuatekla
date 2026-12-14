# STATUS

更新时间：2026-12-14 · 分支 `feat/desktop-app`（从 `feat/t3-main-material` 的 `b0fd03c` 拉出）

## 当前阶段

团队桌面端第一期，交互设计已用 HTML 原型逐条确认，后端尚未开始。

- 角色：深化导出上传，服务器识别，计划复核、分配班组并出单，工艺只读。
- 页面：批次首页、计划复核（构件清单、零件复核、单据预览）、改判汇总。
- 设计见[设计文档](docs/design/2026-12-14-desktop-app-design.md)，原型现状和运行方法见[交接记录](docs/verification/2026-12-14-desktop-app-handoff.md)。

识别链（T3 L1–L8）的状态和任务仍在 `feat/t3-main-material` 维护，本分支不改识别代码。分支点时的识别状态见该分支的 `STATUS.md`。

## 最近一轮（2026-12-14）

- 确认的决定：批次与权限、确认条件、选项字典与组织架构、单据规则和模板版式、任务单编号、改判回流与规则版本、给 Claude Code 的接口草案。
- 原型源码放在 `prototypes/desktop-app/`，构建产物输出到被忽略的 `outputs/desktop-app-prototype/`。在本工作树构建，产物和原构建逐字节一致。每轮修改都用 Playwright 跑过流程，没有页面错误。
- 没有运行 Python 单元测试，本分支没有改动 `src/`。

## 风险与注意事项

- 导出器还没读取模板需要的属性（`USER_FIELD_4/1`、`WEIGHT_NET/GROSS`、`AREA_NET`、`DRAWING.TITLE`），单据里的重量和面积为空。
- 构建脚本会读取用户桌面上的模板 xls，取示例行。换机器运行时要改脚本里 `TEMPLATE_XLS` 的路径。
- 原型的跨页状态存在浏览器 localStorage 里，只用于演示。

## 下一步

1. 请用户回复设计文档第 10 节的两个问题：构件类型代码要不要拦住确认；型材零件不进任何下料单是不是漏洞。
2. 定后端方案，先实现给 Claude Code 的只读改判接口。
3. 导出器补读上述 Tekla 属性。
