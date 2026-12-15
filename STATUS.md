# STATUS

更新时间：2026-12-15 · 分支 `feat/desktop-app`（从 `feat/t3-main-material` 的 `b0fd03c` 拉出）

## 当前阶段

团队桌面端第一期，交互设计已用 HTML 原型逐条确认，后端尚未开始。

- 角色：深化导出上传，服务器识别，计划复核、分配班组并出单，工艺只读。
- 页面：批次首页、计划复核（构件清单、零件复核、单据预览）、改判汇总。
- 设计见[设计文档](docs/design/2026-12-14-desktop-app-design.md)，原型现状和运行方法见[交接记录](docs/verification/2026-12-14-desktop-app-handoff.md)。

识别链（T3 L1–L8）的状态和任务仍在 `feat/t3-main-material` 维护，本分支不改识别代码。分支点时的识别状态见该分支的 `STATUS.md`。

## 最近一轮（2026-12-15）

- 用户确认：流水线不是型材/角钢的构件里的型材零件另行领料，新增“型材下料单”；工序统一写“型材”。原型单据预览已加这张单，T2-4 批次 3 行、合计 13 件，Playwright 无页面错误，见[验证记录](docs/verification/2026-12-15-profile-cutting-sheet.md)。
- 用户确认：构件类型代码未识别时拦住确认，须人工选定。原型已把它列入关键项；规则未定前自动识别全为空，本批 4 个构件都要人工选。同一记录有实测。

- 后端技术选型已定：C# 外壳（.NET Framework 4.8）内嵌 WebView2；Python FastAPI；PostgreSQL；先做 Windows 单机版，跑通后迁到 Windows Server；桌面端代码另开新仓库 `I:\zijinhua-desk`；型材下料单规则改在生成器仓库。结构草案、数据量风险和待定项见[后端方案](docs/design/2026-12-15-desktop-backend-design.md)。T2-4 批次数据偏大，是因为导出器带出了螺栓高精度实体（占 89%）。对照实验删掉这个字段后，识别结果完全一致，原始导出从 182 MB 降到 34 MB，运行目录从 583 MB 降到 72 MB，见[对照实验](docs/verification/2026-12-15-bolt-solid-ab.md)。

## 上一轮（2026-12-14）

- 确认的决定：批次与权限、确认条件、选项字典与组织架构、单据规则和模板版式、任务单编号、改判回流与规则版本、给 Claude Code 的接口草案。
- 原型源码放在 `prototypes/desktop-app/`，构建产物输出到被忽略的 `outputs/desktop-app-prototype/`。在本工作树构建，产物和原构建逐字节一致。每轮修改都用 Playwright 跑过流程，没有页面错误。
- 没有运行 Python 单元测试，本分支没有改动 `src/`。

## 风险与注意事项

- 导出器还没读取模板需要的属性（`USER_FIELD_4/1`、`WEIGHT_NET/GROSS`、`AREA_NET`、`DRAWING.TITLE`），单据里的重量和面积为空。
- 构建脚本会读取用户桌面上的模板 xls，取示例行。换机器运行时要改脚本里 `TEMPLATE_XLS` 的路径。
- 原型的跨页状态存在浏览器 localStorage 里，只用于演示。

## 下一步

1. 在 `I:\zijinhua-desk` 搭服务器骨架和表结构，先实现给 Claude Code 的只读改判接口。
2. 用 600–700 构件的真实批次实测导出和识别的耗时与磁盘占用。
3. 与深化商定构件类型代码自动识别规则；未定前每个构件都要人工选。
