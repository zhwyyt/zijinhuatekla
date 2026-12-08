# T3 主流程产物交接字段初审

日期：2026-12-07  
基线：`feat/t3-main-material` 工作树，HEAD `0bdee09b6adcb3ebfb7e65b9a5a9cb51393891f2`；调查时工作树包含未提交改动。  
方式：静态追踪正式离线编排和独立入口代码，未重跑产物或测试。

## 正式主流程的数据交接

| 文件/产物 | 写入者 | 主要内容 | 后续读取者 | 已确认的来源/身份校验 |
|---|---|---|---|---|
| 冻结 `batch/manifest.json`、`assemblies.json`、`connections.json`、`parts/*.json` | 独立 `TeklaRecognitionExporter.exe`，历史实跑入口见 2026-11-25 批跑审计 | batchId、目标/上下文实例、装配树、模型声明与逐实例原生证据 | 几何、特征、关系、候选切片、附件、角色和发布入口 | 6,028 目标件、439 上下文件的实际 T3 导出/回放已记录。manifest 内记录文件 SHA；识别阶段按 TARGET/CONTEXT、单位、GLOBAL 坐标和实例来源校验。导出器源码在独立工程，当前沿已运行的输出契约核对，不将源码位置当作流程缺口。 |
| `selection/manifest.json` | 同批选择检查/导出入口 | 选择模型、根构件及选择状态 | `run_batch.geometry_stage`、`check_delivery.py` | 与冻结批次根构件及模型核对，并要求 selectionUnchanged、workPlaneRestored；历史批次实跑已核该交接。 |
| `native-cache/<partId>.json` | `cache_native.py` | 原生表示摘要 | `geometry_stage` | 按实例 ID 和源文件 SHA 命中，否则现场重新汇总原生表示。缓存不是几何事实的权威来源。 |
| `geometry/实例几何证据.json` | `run_batch.geometry_stage` | batchId、单位、坐标系、parts、unavailableParts、contextParts；每件局部段、面边、材料边界、孔/切割等事实 | 特征、L3关系、L6候选、L7主材、附件/角色、发布和复核页 | 目标实例覆盖 manifest；逐件 sourceSha256 对照冻结原文件；L3 还核对目标与上下文集合、batchId、GLOBAL/mm。 |
| `directions/方向候选与实际跨度.json` | `run_batch.geometry_stage` | 每件方向组、局部区域与实际跨度 | L6候选；主材重算路径 | sourceSha256 绑定完整几何 JSON，batchId一致。 |
| `groups/构件方向分组.json` | `run_batch.geometry_stage` | 按构件聚合的方向组 | L6候选、切片、主材 | directionReportSha256 绑定方向文件，batchId一致。几何失败导致缺方向组时另写问题文件。 |
| `features.json` | `publish_review.collect_features` | 逐目标实例零件特征 | 当前主材/特征发布页 | 文件顶层 geometrySha256 绑定几何 JSON；发布核对特征实例集合等于 TARGET 集合。 |
| `interfaces/relations.json` | `geometry_facts.part_relations.export_relations` | 有限面/边关系、端部关系、螺栓关系、焊缝声明、unavailableParts 和 issues | L6候选、主材、附件、正式角色 | schema、几何 SHA、manifest SHA、连接声明 SHA、目标/上下文实例及源文件 SHA。 |
| `candidates.json` | `run_spatial_axis_trial.py` | 构件方向候选、路径段分配/问题、接续候选、关系见证 | 候选切片与主材 | batchId、geometrySha256、relationsSha256、groupsSha256。方向文件摘要通过 groups 中的 directionReportSha256 间接核验。 |
| `sections/<assembly>.json` | `run_frozen_main_material.py` 内部切片逻辑或 `run_candidate_sections.py` | 主轴与局部站位切片、每站截面和问题、candidateSha256 | 主材；附件；角色；牛腿 | 主材入口复用缓存时核对 batchId、候选轴 SHA 和位置实例集合；角色核对切片文件 SHA 等于 ledger.sectionsSha256；附件核对同值；牛腿独立入口目前只核对 batchId/构件名。 |
| `ledgers/<assembly>.json` | `run_section_main_material.run` 经冻结入口调用 | L7 每件 MAIN/OUTSIDE_BODY/REVIEW、区段、L8形状与轴线形态、sectionsSha256、candidateSha256 | 发布、附件、角色、主材审核 | 发布核对 batchId、assembly、候选 SHA、MAIN/O-B/REVIEW 实例集合及切片摘要。角色核对台账与切片实例；附件记录 ledger SHA。 |
| `attachments/<assembly>.json` | `run_attachment_units.py` | 已确认主体 ID、主体轴、非主材局部单元、关系见证、牛腿/承托架输入特征、bodySideRelations | 综合角色、独立牛腿、承托架、发布/审核 | relation schema、geometry SHA、manifest SHA、ledger SHA、batchId、assembly 和 bodyIds/parts 覆盖。 |
| `零件角色.json` | `assembly_part_roles.export_part_roles` | 逐实例 role/main/evidence、牛腿组和待核原因、夹板清单 | 承托架入口、角色复核页 | 写入 batchId 与目标实例覆盖；独立承托架校验 batchId 和实例集合，但角色结果本身没有 geometrySha256。标准角色入口也通过写盘后读取此 JSON。 |
| `承托架.json` | `support_brackets.export_support_brackets` | 梁侧承托组、实例角色、接触见证和各构件状态 | 承托架复核页/下游人工复核 | 输出 geometrySha256；输入验证依靠角色 batchId/实例集合、附件 geometry SHA 和主材 bodyIds。宿主配置未绑定摘要。 |
| `牛腿识别.json` | `profile_corbels.export_profile_corbels` | 牛腿单元、实例角色和待核分支 | 牛腿复核 | 顶层 batchId。入口校验附件 schema、几何 SHA、batchId、构件和实例覆盖；宿主配置未绑定摘要。可选切片只核 batchId/构件名。 |
| `构件试跑汇总.json` 和主材/特征 HTML | `publish_current.py` | 构件类型、主材系统/形态、逐件主材和零件特征复核 | 人工复核 | 主流程检查几何/特征/候选/台账/切片的来源与覆盖；成员前缀规则配置目前没有稳定写入结果来源摘要。 |

## 当前可见的契约断点

1. **L3 的计算完整性没有沿候选边传播。** `relations.json` 含零件对 `issues` 和无面实例 `unavailableParts`；`run_spatial_axis_trial.py` 读取关系列表并生成候选，但输出没有保留 L3 的这两组诊断。下游可能只看到关系边不存在，不能仅凭现有字段区分“未测/计算失败”和“确无关系”。是否改变 L7 成员结果尚待案例验证。
2. **关系文件的身份和数据摘要并不等于计算完整。** 当前 load_relations 校验 schema、几何 SHA 和 manifest SHA；没有在加载边界阻止带局部 issue 的文件。后续整改应传局部问题状态并按相关实例对/站位限制影响，具体范围需由案例确定。
3. **台账同时承载 L7 和 L8 结果。** `run_section_main_material.py` 先固定主材成员，再产出 bodySegments、bodyForm；代码对输出 MAIN 集合与 `main_ids` 以及分段成员做了相等断言。产物绑定上游切片和候选摘要，但要逐段对照人工标签才能确认形状解释是否正确。
4. **配置输入只有部分留痕。** 前缀类型、宿主类型和吊耳模板影响显示或角色结果，但上述输出缺少一套统一的配置摘要集合。几何一致、batchId相同并不保证规则版本相同。
5. **多个独立入口对可选/缺失切片的合同不同。** 正式角色入口在无 sectionsSha256 时添加待核并继续；附件生成器跳过没有切片的构件；牛腿入口随后按附件逐构件打开文件，会因附件缺失终止。传递状态、产物覆盖和 CLI 退出行为尚未统一。
6. **角色/承托架的独立重跑弱于核心批跑。** 角色文件无 geometrySha256，承托架校验对象 ID 和 batchId，几何一致性依赖附件文件摘要；独立指定其他角色文件时不能直接证明它基于当前几何。角色宿主配置和牛腿宿主配置也未纳入输出摘要。
7. **方向分组失败原因没有传到主材待核。** `run_batch.geometry_stage` 将方向分组异常写入 `geometry-issues.json`，但 `offline.py axes` 不读取该文件；分组失败的构件不会进入 L6 候选。`run_frozen_main_material.py` 对缺候选构件使用通用“方向资料不完整或缺少实材方向候选”原因。因此有待核状态，但丢失了具体分组失败原因。发布页依赖主材台账/审计原因，不读取 `geometry-issues.json` 补回具体原因。

## 下一步要验证

- 将几何事实逐字段连到全部正式消费者，确认解释器是否又读原始 finalFaces/loops 或二次选择宽面、端面、厚度和孔槽。
- 追踪关系 issues 到受影响的实例对、候选路径、切片站位、ledger、角色和发布项，确定是诊断丢失还是业务结论受影响。
- 将 geometry-issues.json 中方向分组失败追到缺候选、主材台账和最终发布的原因字段。
- 用缺失附件/切片、同 batchId 但不同几何/切片和不同配置的组合，静态核对每个独立入口预期拒绝/待核行为。此次仅列出源代码行为，没有构造组合运行。
- 抽取人工确认案例，对 MAIN 成员集合、区段、形状和逐件角色分别对账，避免用形状吻合推导成员吻合。
