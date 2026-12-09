# T3 几何操作函数逐项核查

日期：2026-12-08  
范围：`feat/t3-main-material` 当前工作树中 `cases/t3-geometry-ownership.json` 登记的 43 个函数。调用关系同时检查 `src/`、`tools/`、`tests/` 和正式离线批跑入口。函数登记表示函数体仍有几何运算或原始实体读取，不代表函数无用，也不等于新增违规。

## 2026-12-08 迁移续办

本轮从正式路径中 13 个仍含几何运算的目标函数继续迁移，其中 10 项已完成。L7 的 `local_occupancy`、`local_side_attachment` 和型材 `_junction` 改为消费站位/接续事实；L8 `match_section` 与 `section_findings` 改为消费站位布局、内板分段事实；5 个牛腿/附件角色函数改为消费 L2/L3 派生测量。新事实随正式阶段产出，缺项保留到行级或候选级复核。具体职责和输入字段见对应模块及专项测试。

牛腿链以 511 件冻结批次从几何、关系、主材和附件阶段重建后回放，得到 11 组牛腿、38 个材料实例；与历史的 11 组数量一致。另列 5 条支路候选待核，未把待核支路并入已确认分组。L7 缺事实回放使用 `T3-4GL-65`，分别删除同编号侧置件、占位件的材料顶点，各只影响目标件状态，其他 144 件及构件汇总不变。全套测试 517 项通过、14 项跳过；归属检查登记 23 个仍含几何运算函数，边界问题 0。

吊耳 `lifting_match` 和夹板 `bolt_stack`、`splice_joints` 仍未迁移。吊耳的旧实现把模板轮廓偏差、双脚宿主接触和周边包络一起判成单个候选；提议接入被审查指出会改变缺事实时的角色结果，并把测量放入报告入口。夹板链在 L3 已有成对螺栓面见证，但与当前按三参与实例、层间范围及轴向分区识别夹板组的规则并非同一事实。需先确定这些事实由哪一阶段生产，以及缺项时局部角色如何表达，避免消费层继续重测或改变原分类。

2026-12-09 补记：`bolt_stack` 的螺栓组轴向与参与实例改由 L3 `bolt_interfaces.bolt_stack_measurements` 生产，经 `partRelations` 的 `boltStackFacts` 交付；`splice_plates.bolt_stack` 只读 `MEASURED` 记录，已从归属清单移除。全套测试 519 项通过、14 项跳过；归属检查 22 个登记函数、边界问题 0。本次只有合成测试，未做冻结批次回放。`lifting_match`、`splice_joints` 仍待迁移。

## 结论

| 处置类别 | 数量 | 结论 |
|---|---:|---|
| T3 主材、附件或角色正式判断 | 23 | 有正式入口调用。保留业务判断，几何测量逐项迁到几何事实生产者；不是删除清单。 |
| 正式采集和单件事实准备 | 3 | 由 L1/L2 生产源数据或事实，保留在上游入口。 |
| 旧试验、专项审核和 CAD 对照 | 15 | 当前正式 `offline.py all` 未调用这些函数。保留可运行对照入口，标清与正式链的边界。 |
| 只有测试调用 | 2 | 保留为历史回归依据；尚无生产入口调用证据。 |
| 合计 | 43 | 43 项均已逐项确认调用类别和处置，不表示 23 项正式几何迁移都已完成。 |

## 正式判断函数

|函数|当前调用去向|核查结论与处置|
|---|---|---|
|`attachment_regions.profile_branch`|`run_attachment_units.run`|生产附件分支解释。L2 型材端点/轴线与局部面法向、L3 根部接触生成 `profileBranchMeasurements`；本函数只读测量值，原角度、根部优先级及外端判据不变。七组冻结分支方向、长度和端点回归一致。|
|`attachment_regions.group_branches`|`run_attachment_units.run`|生产分支组合。用接触面方向和接触位置归组。保留归组条件，将分支坐标下的方向、比例和接触量交给事实生产者。|
|`profile_body_sections._junction`|`profile_body_sections` 内部三处|生产主材连续候选。混合端面接续、间隙占位、候选关系和业务接续判断。拆成可复用的跨站/端面见证及 L7 接续判定。|
|`profile_body_sections.bridging_land`|`_junction`|几何见证已迁至 `geometry_facts.profile_junctions.bridging_land`，消费层保留对跨站接续的接受条件。输出中间板编号、型材侧面号及主体侧面号。|
|`profile_body_sections.end_face_contact`|`_junction`、`run_section_main_material.settle_nonmembers`|几何测量已迁至 `geometry_facts.profile_junctions.end_face_contact`。有限端面接触与完整覆盖仍由 `full_face` 分开表达；L7 保留各自原接续和余件归属条件。|
|`profile_body_sections.angle_dimensions`|`profile_body_sections`|角钢截面的六边形拓扑和两腿尺寸测量已迁到 `geometry_facts.sections.angle_section_dimensions`；L8 保留兼容入口并使用测量结果命名。|
|`profile_corbel_roles._axes`|`_plate_role`|本函数已移除。型材牛腿板的位置、外伸量、腹板侧和宿主接触面改由 `geometry_facts.profile_attachments.profile_plate_position` 测量；`_plate_role` 保留连接板/加劲板角色条件。|
|`profile_corbel_roles._plate_role`|`recognize_profile_corbels`|牛腿角色判断仍留在此函数。L2/L3 派生的局部坐标、外伸量、腹板侧及接触面号已由 `geometry_facts.profile_attachments.profile_plate_position` 测量。连接板/加劲板条件未迁出。|
|`profile_corbel_roles.recognize_profile_corbels`|`recognize_assembly_corbels`、独立牛腿入口|正式牛腿识别。当前整体函数混合使用已交付附件分支和几何点投影来定位外端螺栓。将螺栓相对根部的投影事实提前交付，保留牛腿单元与待核判定。|
|`profile_corbel_roles.recognize_assembly_corbels`|`assembly_corbel_roles`、独立牛腿入口|正式拼板/组合牛腿判定。读取主体轴、根部、外端点和侧向偏移。所需方向、跨度和根部相对量应作为附件事实，单元边界与类别解释保留在消费层。|
|`profile_corbel_roles._section_roles`|`recognize_assembly_corbels`|正式牛腿内部拼板 H 命名。混合截面方向、共长与两侧位置计算。改为消费站位截面拓扑、方向和跨度事实，保留无歧义命名。|
|`profile_corbel_roles._substantial_web_contact`|`_section_roles`|正式翼缘/腹板接触判断。L3 交接触面积，L2 交有限面净面积和法向。角色层按面号组合两侧方向及已发布面积比例，不再投影面环或读取原始面列表。|
|`profile_corbel_roles._face_area`|`_substantial_web_contact`|原消费层重复投影面环并扣孔的测量已迁到 L2 `faceAreaFacts`。牛腿规则按接触见证中的面号读取两侧净面积；旧快照缺事实时截面命名待核并提示重建单件几何。|
|`plate_joint_roles.lifting_match`|`assembly_part_roles._joint_candidates`|正式吊耳候选。模板匹配是业务规则；吊耳轮廓偏差、孔净空和双脚宿主见证属于几何事实，应拆开交付。|
|`section_main_material.strip`|`run_section_main_material.run`、`section_plate_roles`|条板中心线、轴向和长宽测量已迁到 `geometry_facts.sections.strip_facts`；分类层保留兼容入口，L7/L8 共用同一测量结果。|
|`section_main_material.match_section`|`name_plate_segment`、旧 `follow_shared_wall_cells`|正式 L8 调用时只负责已固定成员命名；内部模板仍直接算板带交点、间距和覆盖。把布局量迁入站位截面事实，命名映射保留 L8。旧共壁追踪只有测试调用，另列历史对照。|
|`section_plate_roles.cavity_of`|`section_findings`|箱腔区域测量已迁至 `geometry_facts.sections.cavity_facts`；L8 角色解释继续消费按已识别箱壁生成的腔体。|
|`section_plate_roles.section_findings`|`assembly_part_roles.export_part_roles`|正式腹板/隔板/加劲板角色证据。当前同一函数混合截面位置测量与用途解释。把腔内覆盖、边界和支承跨度交由事实层，角色分配保留。|
|`section_plate_roles.compound_ribs`|`assembly_part_roles.export_part_roles`|几何量已迁至 `geometry_facts.compound_ribs.compound_rib_measurements`，输出双方板法向、轴向跨度、板厚、接触面法向和重叠面积。角色层保留原纵向加劲前置条件及 `0.20 / 0.9999 / 0.75` 阈值。|
|`splice_plates.bolt_stack`|`assembly_part_roles.r1_splices`|正式螺栓夹板链。螺栓参与者应直接读取 L3 螺栓见证；当前还依据组坐标计算轴和点列。核对 L3 是否完整交付穿越实例和轴向后再移除本地测量。|
|`splice_plates.splice_joints`|`assembly_part_roles.r1_splices`|正式夹板组及配送归并。板层、轴向范围、穿板量属几何事实；两组螺栓和主材成员的业务配对保留在角色层。|
|`run_section_main_material.local_side_attachment`|同文件主材入口|正式 L7 余件排除。现场从原始顶点和最终面测宿主材料带侧方搭接。迁为以轴、站位、实例为键的局部占位/侧置事实，L7 只消费事实。|
|`run_section_main_material.local_occupancy`|同文件主材入口|正式 L7 局部占位与端部未接替判断。现场重算占位范围、横截面积交叠与材料带包络。迁为站位占位和连续宿主见证，L7 做归属决定。|

## 上游生产与对照入口

|函数|当前调用去向|核查结论与处置|
|---|---|---|
|`run_native_model_representation_audit.summarize_part`|`cache_native.calculate`、`run_batch.geometry_stage`|L1 原生记录和最终实体的摘要生产者，缓存只按实例及源摘要命中。保留在采集/单件事实入口。|
|`audit_instance_geometry.extract`|本文件 `generate`、`run_batch.geometry_stage`|冻结实例身份、原始记录与实体的读取/解包入口。其 `intersection` 是实例 ID 集合交集，不是几何运算。保留在 L2 前置采集校验。|
|`audit_instance_geometry.assembly_context`|本文件 `generate`、`run_batch.geometry_stage`|收集目标之外的装配上下文实体，服务 L3 同批关系。属于上游事实准备，保留并继续校验实例来源。|
|`direction_groups.surface_moments`|仅旧 `analyze_direction_groups` 和测试|旧整件表面积矩试验。正式方向来自 `geometry_facts.directions`。保留试验，不列为正式 T3 消费者。|
|`direction_groups.analyze_direction_groups`|`native_section_trial.axis_candidates`、`run_direction_group_audit`|旧整件方向候选与审核。正式离线候选未调用。保留单独试验入口。|
|`local_direction_groups.analyze_local_direction_groups`|`run_local_direction_group_audit`|旧局部方向审核。正式批跑直接调用同模块的 `group_instance_candidates`，不是该旧入口。保留并明确试验用途。|
|`local_plate_geometry._angle`|仅 `local_plate_geometry` 内部|旧 CAD/局部板分析辅助。正式方向模块使用 `geometry_facts.directions._angle`，同名不代表共享实现。保留试验内部调用。|
|`local_plate_geometry._clean_ring`|仅旧 `_prism`、`_strips`|旧轮廓清理。保留试验内部调用。|
|`local_plate_geometry._match_regions`|仅旧 `_prism`、`_strips`|旧局部多边形拟合/偏差对照。保留试验内部调用。|
|`local_plate_geometry._prism`|仅 `analyze_local_plate_geometry`|旧挤出棱柱验证。保留 CAD/局部板试验。|
|`local_plate_geometry._rectangle_axes`|仅 `analyze_local_plate_geometry`|旧二维矩形方向测量。保留试验内部调用。|
|`local_plate_geometry._region`|旧 `_prism`，以及新事实模块内的同名私有实现|局部旧实现与 `geometry_facts` 实现不能按名称等同。保留旧脚本可复现性。|
|`local_plate_geometry._strips`|仅 `analyze_local_plate_geometry`|旧板带候选测量。正式 L7/L8 使用独立入口，保留 CAD 对照。|
|`local_plate_geometry._support_faces`|仅 `analyze_local_plate_geometry`|旧局部面号匹配。保留 CAD 对照。|
|`local_plate_geometry._world`|仅 `analyze_local_plate_geometry`|旧局部坐标回到全局坐标。保留 CAD 对照。|
|`local_plate_geometry.analyze_local_plate_geometry`|旧局部方向审核、`run_local_plate_geometry`、CAD 试验|单件几何专项计算。正式 L2 由 `audit_instance_geometry.explain` 生产，不调用它。保留隔离试验入口。|
|`native_section_trial.prepare_part`|旧方向审核、CAD 脚本和本文件旧试验|从冻结实体构造旧试验面壳，不是当前 L2 `sectionShell` 生产者。保留历史对照，不接入正式链。|
|`native_section_trial.run_trial`|仅旧 `native_section_trial` CLI 与测试|试切片及报告入口。当前主材走 `run_candidate_sections` 和 `geometry_facts.sections`。保留旧试验。|
|`attachment_regions.end_witnesses`|仅 `test_attachment_regions`|正式附件读取 L3 已发布根部接口，不调用此局部重新投影算法。保留测试对照；以后删前需确认外部调用。|
|`section_main_material.follow_shared_wall_cells`|仅 `test_section_main_material`|旧模板共壁追踪，当前主材先定成员后由 L8 命名，不调用。保留历史回归，不进入正式主链。|

## 整改边界与下一步

43 项中 23 个正式判断需要逐项区分测量和角色规则。本轮及此前已迁移 L2 有限面净面积、共用截面条板尺寸、角钢截面尺寸、型钢牛腿附件相对宿主的位置和接触面、型钢外伸分支的轴向投影和端点位置，以及型材端面接触/覆盖测量。对应的业务角色规则仍留在消费层；旧数据缺测量字段时保持待核。其余项只有在找到同口径的事实字段、明确缺项状态并通过反例后再迁移。例如“型材完整端面覆盖”与“截面局部相交”语义不同，L3 单片接触面积也不能代替双方净面积占比。

明确可删除的函数：本清单中**没有**。17 个非正式函数也有测试或独立入口价值。正式迁移优先顺序为：

1. L7 型材连续与换板：`_junction`，连同端面共同覆盖和跨站材料带。端面接触与中间换板见证已迁移。
2. L8 及主体内板角色：`match_section`、`section_findings`。箱腔和组合纵肋的几何测量已迁移，`strip` 的中心线与尺寸测量已迁至 `geometry_facts.sections.strip_facts`。
3. 附件、牛腿、吊耳和夹板：继续核对共板分支测量、拼板 H 组、吊耳轮廓/孔净空以及夹板螺栓轴/跨度测量，保留 `profile_branch`、`_section_roles`、`lifting_match`、`bolt_stack`、`splice_joints` 的角色与组合条件。

本轮后仍登记 33 个含几何操作的函数，归属边界检查 0 条问题。几何操作计数下降表示相关测量已进入事实模块，不表示所有正式计算均已迁完。完整静态调用扫描与历史批次调用摘要见[上一版逐函数调用调查](2026-12-07-geometry-function-callers.md)。
