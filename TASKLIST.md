# TASKLIST

更新时间：2026-12-15 · 分支 `feat/desktop-app`。识别链任务仍在 `feat/t3-main-material` 的 TASKLIST 维护。

## 后端第一期

- [ ] 建新仓库 `I:\zijinhua-desk` 骨架（[后端方案](docs/design/2026-12-15-desktop-backend-design.md)）；PostgreSQL 单机安装与备份方式。
- [ ] 在装焊任务单生成器仓库补“型材下料单”规则和测试。
- [ ] 大批次实测：导出 600–700 构件的批次，记录导出/识别耗时和磁盘占用，据此定上传格式和产物保留期限。
- [ ] 识别导出器源码并入本分支（目前只在 `exp/tekla-native-part-drawing` 上有提交）。
- [ ] 识别导出器加选项，跳过螺栓高精度实体（与零件图读取器共用源码，不能直接删）。改完后重导 T2-4 批次，按[对照实验](docs/verification/2026-12-15-bolt-solid-ab.md)的方法回归。
- [ ] 建 PostgreSQL 表结构：用户、批次与操作记录、复核状态（人工层与识别层分开）、改判、配置、任务单编号序列。
- [ ] 实现批次流程接口：上传、识别排队、复核状态、确认、作废、转交、任务单编号序列。
- [ ] 实现给 Claude Code 的改判接口（[设计文档](docs/design/2026-12-14-desktop-app-design.md)第 7 节），先做只读部分。
- [ ] 服务器调用装焊任务单生成器的 `classification_rules` 出单。版式对齐公司模板，配送单列照生成器，任务单“备注”列留空。
- [ ] 接入 linggoujian 拆板引擎（拆型材 C）和数据对比 sheet。
- [ ] 组织架构、工序/外形/流水线字典、清单模板、构件类型代号和代码改为服务器配置。

## 导出器与识别（对接时处理）

- [ ] Tekla 2017 导出器补读 `USER_FIELD_4/1`、`WEIGHT_NET/GROSS`、`AREA_NET`、`DRAWING.TITLE`。
- [ ] 桌面端“获取选中构件”读取 Tekla 当前选择，并按所选清单模板读取属性。
- [ ] 识别侧：待核零件给兜底角色（同编号零件的角色，否则附件），用基准集回归。需在 `feat/t3-main-material` 上按 AGENTS.md 规则变更流程做。
- [ ] 构件类型代码自动识别：规则待用户与深化确定。
