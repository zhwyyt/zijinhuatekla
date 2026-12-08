# T3 几何归属清单的 45 个函数

核查范围为 feat/t3-main-material 当前工作树。以检查器的 45 个文件/函数标识为底表，追查 src、tools、tests 中的定义、导入、调用和回调，并用 Python cProfile 对正式阶段记录真实调用。入口和交接见[分层数据流图](../design/2026-12-04-recognition-data-flow.md)。

|当前用途|函数数|证据|
|---|---:|---|
|正式识别或角色判断及其辅助测量|25|23 项有实件调用；另 2 项在正式条件分支内，合成用例触发。|
|正式采集和单件事实准备|3|混合柱批跑执行 extract、assembly_context、summarize_part。|
|专项试验、方向审核或 CAD 对照|15|从旧方向审核、旧切片或 CAD 脚本可达。正式 L6 使用同文件导出的 group_instance_candidates，未调用旧的 analyze_local_direction_groups。|
|仓库内只查到测试引用|2|end_witnesses、follow_shared_wall_cells 都有单测执行。外部脚本不在扫描范围。|

### 正式路径

```mermaid
flowchart TD
    B["批跑 offline.py"] --> G["geometry_stage：采集与单件事实"]
    G --> A["关系和方向候选"]
    A --> S["冻结候选、取实材截面"]
    S --> M["identify_body：先确定成员"]
    M --> N["describe_body → name_plate_segment：固定组命名"]
    M --> E["主材清单及切片"]
    N --> E
    E --> U["run_attachment_units：外伸分支及接触"]
    U --> R["recognize-part-roles：零件角色与承托架"]
    U --> C["recognize-corbels：独立牛腿报告"]
```

**混合柱的 232 次模板调用。** T2-3GKZ-12 共 90 件，L7 确定 11 件主材。逐站命名时 name_plate_segment 调用 match_section 232 次；匹配角色的实例集合必须等于 L7 传入的成员集合。该模板在这条路径上的返回值是区段名称和已定成员的角色。型材路径另有 angle_dimensions，在确认型材之后追加角钢尺寸证据。

**两种“端面接触”不能直接互换。** 正式 L3 的 profileEndInterfaces 以已定位的直型材整端面为起点，区分间隙、部分覆盖、遮挡和竞争对侧。主材侧 end_face_contact 有两个调用点。其一是 _junction 在未传 lands 时检索局部重叠；当前批跑显式传入 lands，这条兼容路径由合成用例覆盖。其二是 settle_nonmembers 处理越过主材末端的斜端块，要求最外端面由宿主一个或多个共面面片合起来完整覆盖，结果用于解释剩余件。旧函数的轴向筛选为 45°，共面距离为 0.1 mm，有效重叠面积大于 0.01 mm²；整端覆盖还用 0.1 mm 缓冲。L3 的整端判据按单个接触片检查至少 99% 面积和覆盖，允许保留间隙候选。替换前须验证“两片共同覆盖”和“有间隙但相向”两组正反例。

**整理顺序。** 建议先将 stable_sections 的跨站截面偏移、孔数与轮廓偏差交由已有切片几何模块输出，L7 继续负责确认型材。这一项在两根冻结梁上有实测调用。随后对照 L3 补端部覆盖和中间板两侧接续证据，再处理依赖已确认主体的牛腿、隔板与加劲测量。采集入口、试验入口及只有测试引用的函数分别保留用途，是否退役需单独决定。

### 逐函数对照

表中源文件链接指向当前定义。直接上游列给出调用者或回调登记点，同一调用者的多个代码位置合并展示。实件列只统计进入函数，包含返回待核或空结果的调用；未进入的正式分支另用单测交叉验证。

#### 正式主材、截面和清单（10 项）

|函数|直接上游|输入、输出与去向|实件调用次数|归属意见|
|---|---|---|---:|---|
|[stable_sections](../../src/zijinhua_tekla/classifiers/profile_body_sections.py#L13)|`profile_body_sections.profile_body_sections`、`run_section_main_material.identify_body`|站位多边形、孔和路径方向 → 校正横向偏移，对照相邻轮廓，给 L7 稳定站位及连续范围。|30|迁相邻站实测|
|[_junction](../../src/zijinhua_tekla/classifiers/profile_body_sections.py#L164)|`profile_body_sections.profile_body_sections`|稳定区间、两端切片、连接、间隔站 → 接续见证或待核；由 L7 决定是否接续。|16|拆测量与接续决定|
|[bridging_land](../../src/zijinhua_tekla/classifiers/profile_body_sections.py#L148)|`profile_body_sections._junction`|端部间通道、接触面号和中间板法向 → 桥接板两侧分别接到的实例及面号。|0（单测 2）|复用 L3 面对，补轴向两侧见证|
|[end_face_contact](../../src/zijinhua_tekla/classifiers/profile_body_sections.py#L107)|`profile_body_sections._junction`、`run_section_main_material.settle_nonmembers`|型材、宿主最终面和轴向 → 面号及重叠面积；支持部分相交、整端多面覆盖两种要求。|0（单测 10）|按两种要求对账，见下文|
|[angle_dimensions](../../src/zijinhua_tekla/classifiers/profile_body_sections.py#L55)|`profile_body_sections.profile_body_sections`|已确认型材的重复截面 → 角钢两肢及厚度，写入 profileEvidence；不参与成员入选。|392|尺寸归事实，说明留给下游|
|[strip](../../src/zijinhua_tekla/classifiers/section_main_material.py#L107)|`section_plate_roles.cavity_of`、`section_plate_roles.section_findings`、`run_section_main_material.run`|站位多边形 → 板带中心、方向、宽厚；用于候选板带、分段命名及箱腔内部板识别。|49883|多入口共用同一份站位板带|
|[match_section](../../src/zijinhua_tekla/classifiers/section_main_material.py#L120)|`section_main_material.follow_shared_wall_cells`、`section_main_material.name_plate_segment`|板带、连接和竖向参考 → BOX/H 角色组合；当前正式命名入口要求实例集合与 L7 固定组相同。|1968|布局测量归事实，命名留 L8|
|[attachment_evidence](../../tools/run_section_main_material.py#L59)|`run_section_main_material.run`|候选件与已定箱壁或翼缘的孔环、面和接触 → 孔内或叠贴见证，供清单将待核转为主体之外。|413|补有限面和厚度层位见证|
|[local_side_attachment](../../tools/run_section_main_material.py#L111)|`run_section_main_material.run`|主体组、侧板、直接连接及沿轴站位 → 局部侧置搭接证据，用于排除侧附件。|22|补相对主体侧置见证|
|[local_occupancy](../../tools/run_section_main_material.py#L165)|`run_section_main_material.run`|候选件顶点、主体站位、材料带和连接 → 局部占位或端部未接替证据。|9|复用逐站材料带并记录区间|

#### 正式附件与零件角色（15 项）

|函数|直接上游|输入、输出与去向|实件调用次数|归属意见|
|---|---|---|---:|---|
|[profile_branch](../../src/zijinhua_tekla/classifiers/attachment_regions.py#L75)|`run_attachment_units.run`|型材两端、根部关系、主体轴和空间状态 → 根端、外端、侧伸方向与长度，供外伸分支分组。|558|保留分支判断，迁相对方向与位置|
|[group_branches](../../src/zijinhua_tekla/classifiers/attachment_regions.py#L120)|`run_attachment_units.run`|已定分支、接触面向与板面、连接 → 更新分支成员、共用板和相邻件。|4|迁分支坐标下的位置与接触方向|
|[_axes](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L22)|`profile_corbel_roles._plate_role`|型材自身坐标轴 → 正交的局部坐标基，供板件定位。|14|复用或交付单件坐标基|
|[_plate_role](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L40)|`profile_corbel_roles.recognize_profile_corbels`|型材规格、板面、接触点和外接关系 → 腹板/翼缘接触和外伸量，给出加劲或接口板角色。|14|迁位置与接触，保留角色组合|
|[recognize_profile_corbels](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L80)|`profile_corbel_roles.recognize_assembly_corbels`|型材分支、根部和外端接口 → 型钢牛腿单元、成员角色、连接推断或待核。|4|迁外端螺栓投影，保留单元判定|
|[recognize_assembly_corbels](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L141)|`profile_corbel_roles.assembly_corbel_roles`|已知分支、外侧接触图、根部与外端 → 组装牛腿、普通接口及待核。|4|迁侧伸方向和跨度，保留分组|
|[_section_roles](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L289)|`profile_corbel_roles.recognize_assembly_corbels`|分支内板件方向、空间位置、共长和贴合 → 唯一拼板 H 的腹板及翼缘角色。|4|迁共长及相对两侧量|
|[_substantial_web_contact](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L333)|`profile_corbel_roles._section_roles`|腹板窄面与翼缘宽面的接触、两侧面面积 → 有效贴合判断，供拼板 H 验证。|10|L3 已有接触面积，另需两面净面积|
|[_face_area](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py#L354)|`profile_corbel_roles._substantial_web_contact`|面环与法向 → 扣孔后的面净面积，充当贴合占比的分母。|20|核对 L2 有限面区域及孔，复用净面积|
|[lifting_match](../../src/zijinhua_tekla/classifiers/plate_joint_roles.py#L21)|`assembly_part_roles._joint_candidates`|板厚轮廓、吊耳模板、双脚接触及周边包络 → 吊耳孔净空与宿主见证，供吊耳候选。|36|迁轮廓偏差与净空，保留模板口径|
|[cavity_of](../../src/zijinhua_tekla/classifiers/section_plate_roles.py#L12)|`section_plate_roles.section_findings`|箱壁截面板带 → 箱内有效空腔多边形，给分腔、加劲和隔板测量。|734|按固定箱壁交付逐站空腔|
|[section_findings](../../src/zijinhua_tekla/classifiers/section_plate_roles.py#L32)|`assembly_part_roles.export_part_roles`|已定主体、逐站材料、板面与接触 → 分腔板、加劲板、横隔板等站位见证。|4|拆腔内位置及覆盖测量和用途判断|
|[compound_ribs](../../src/zijinhua_tekla/classifiers/section_plate_roles.py#L182)|`assembly_part_roles.export_part_roles`|已确认纵肋、第二块板的方向与接触 → 组合纵肋的宿主、接触面及面积。|4|迁相对方向、支承跨度|
|[bolt_stack](../../src/zijinhua_tekla/classifiers/splice_plates.py#L11)|`assembly_part_roles.r1_splices`|螺栓组、三个参与实例及组坐标 → 穿栓三件、法向及点列。|165|对齐 L3 螺栓实例后保留三件条件|
|[splice_joints](../../src/zijinhua_tekla/classifiers/splice_plates.py#L31)|`assembly_part_roles.r1_splices`|两簇螺栓和共用夹板、板实材范围、主轴、主材名单 → 耳板与对接夹板组，进入角色和配送清单。|2|迁层序、穿板和轴向范围；保留配对|

#### 正式采集与事实准备（3 项）

|函数|直接上游|输入、输出与去向|实件调用次数|归属意见|
|---|---|---|---:|---|
|[summarize_part](../../tools/run_native_model_representation_audit.py#L52)|`run_native_model_representation_audit.run`、`cache_native.calculate`、`run_batch.from_cache`|原生路径、截面、操作和最终实体 → 单件原生表示及弧证据，供 extract 按实例取用；缓存命中可跳过。|90|保留采集|
|[extract](../../tools/audit_instance_geometry.py#L29)|`audit_instance_geometry.generate`、`run_batch.geometry_stage`|批次摘要、原生表示、实体、螺栓 → 校验实例并交给 explain 形成单件事实；其中 studs.intersection 是 ID 集合交集。|1|保留采集|
|[assembly_context](../../tools/audit_instance_geometry.py#L75)|`audit_instance_geometry.generate`、`run_batch.geometry_stage`|装配清单、邻件实体和螺栓 → 归属、邻件面与实材范围，供跨件关系使用。|1|保留采集|

#### 专项试验与审核（15 项）

|函数|直接上游|输入、输出与去向|实件调用次数|归属意见|
|---|---|---|---:|---|
|[surface_moments](../../src/zijinhua_tekla/classifiers/direction_groups.py#L13)|`direction_groups.analyze_direction_groups`|各有限面及带孔区域 → 表面积、面积中心、协方差，用于整件方向试验。|0|保留试验|
|[analyze_direction_groups](../../src/zijinhua_tekla/classifiers/direction_groups.py#L44)|`native_section_trial.axis_candidates`、`run_direction_group_audit.main`|准备后的各单件 → 整件表面矩方向及投影组，交给方向审核或旧试切片。|0|保留试验|
|[analyze_local_direction_groups](../../src/zijinhua_tekla/classifiers/local_direction_groups.py#L21)|`run_local_direction_group_audit.main`|已准备的板实体 → 各局部几何候选、方向组及待核范围，交给旧审核脚本。|0|保留试验|
|[_angle](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L13)|`local_plate_geometry._prism`、`local_plate_geometry._strips`、`local_plate_geometry.analyze_local_plate_geometry`|两方向 → 夹角，用于棱柱面组和板带折角验证。|0|保留试验|
|[_clean_ring](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L22)|`local_plate_geometry._strips`、`local_plate_geometry._prism`|二维闭环 → 合并共线点后的边界，用于轮廓匹配。|0|保留试验|
|[_match_regions](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L45)|`local_plate_geometry._prism`、`local_plate_geometry._strips`|两片二维区域 → 边界偏差和面积差，用于验证端部或板带重建。|0|保留试验|
|[_prism](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L51)|`local_plate_geometry.analyze_local_plate_geometry`|现有面壳和候选法向 → 端面、侧面覆盖、截面区域及挤出证明。|0|保留试验|
|[_rectangle_axes](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L162)|`local_plate_geometry.analyze_local_plate_geometry`|截面区域 → 最小包围矩形方向及边长，用于面内跨度。|0|保留试验|
|[_region](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L35)|`local_plate_geometry._prism`|投影后的外内环 → 带孔实材区域，用于端面及侧面比较。|0|保留试验|
|[_strips](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L114)|`local_plate_geometry.analyze_local_plate_geometry`|截面轮廓 → 候选板带中心线、厚度和转角，用于折板解释。|0|保留试验|
|[_support_faces](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L174)|`local_plate_geometry.analyze_local_plate_geometry`|棱柱边、板带两侧 → 对应侧面 ID，用于局部宽面归属。|0|保留试验|
|[_world](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L170)|`local_plate_geometry.analyze_local_plate_geometry`|局部平面坐标与深度 → 三维路径和边界坐标。|0|保留试验|
|[analyze_local_plate_geometry](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py#L181)|`local_direction_groups.analyze_local_direction_groups`、`planar_cad_trial.main`、`run_local_plate_geometry.main`|已准备的单件面壳 → 平板或折板解释、局部段尺寸与方向，供专项试验和 CAD 对照。|0|保留试验|
|[prepare_part](../../src/zijinhua_tekla/classifiers/native_section_trial.py#L25)|`native_section_trial.load_batch`、`curved_cad_trial.prepare_raw`、`curved_cad_trial.compare_faceted_boundary`、`curved_cad_trial.reconstruct_rounded_rod_candidate`、`curved_cad_trial.reconstruct_cut_candidate`、`planar_cad_trial.main`、`run_local_plate_geometry.main`|冻结实例和最终实体 → 有限面壳或待核，供旧截面试验、局部板及 CAD 对照。|0|保留试验|
|[run_trial](../../src/zijinhua_tekla/classifiers/native_section_trial.py#L104)|`native_section_trial.main`|试验装配、候选方向及站距 → 候选站位、材料截面与试验报告。|0|保留试验|

#### 只查到测试引用（2 项）

|函数|直接上游|输入、输出与去向|实件调用次数|归属意见|
|---|---|---|---:|---|
|[end_witnesses](../../src/zijinhua_tekla/classifiers/attachment_regions.py#L23)|`test_attachment_regions.test_projected_gap_is_not_contact`|有限切割端面、宿主面、轴 → 相向投影、重合面积和间距；附件正式入口读取已发布根部接口。|0（单测 1）|仅测试引用，保留作历史对照|
|[follow_shared_wall_cells](../../src/zijinhua_tekla/classifiers/section_main_material.py#L43)|`test_section_main_material.test_shared_wall_preserves_closed_host_and_true_terminal_transition`|主扫描、局部扫描及原模板候选 → 通过共壁追踪箱腔证据。现正式入口在固定成员后命名。|0（单测 3）|仅测试引用，保留作历史对照|

### 回放范围与可复查记录

- 主材共 9 个构件、912 件。混合柱从冻结导出运行几何、特征、关系、候选、主材和发布；另两梁、两柱和圆弧梁从冻结几何与候选运行主材入口；3 个历史构件从冻结切片运行。逐件清单、分段和主体形态与各自冻结基线对齐。
- 附件入口与正式 recognize-part-roles 单独回放 85 件梁及 511 件历史构件。85 件梁识别 1 组承托架，零件角色 JSON 与 roles-side 一致。511 件的旧关系文件缺少当前容差标记，从同批几何重建 1413 条关系后通过，仍有 11 个牛腿。按实例对账，511 件角色与 backing-web-review-20261201/511/roles 一致；更早的 joint-role-rules 基线有 9 件当时待核、后来判为焊接垫板。
- 实件覆盖 26 个清单函数。主材型材、附件分支及截面三个测试模块另跑 35 项，全部通过。bridging_land 和 end_face_contact 分别在测试中进入 2 次和 10 次；整端斜块分支仍缺本轮实件触发证据。试验入口及独立牛腿 CLI 的入口关系按源码核对；动态外部调用不在这次证明范围。
- [逐项调用点和各批次数](I:/zijinhuatekla/outputs/ownership-callers-20261207/callers.json) · [各阶段调用记录及复跑输出](I:/zijinhuatekla/outputs/ownership-callers-20261207)。复查时可在原工作树用 `python -m cProfile -o <记录文件> <阶段脚本> <同批参数>`，或用 `-m zijinhua_tekla.cli` 运行角色阶段。检查器的 45 项基线继续用于监测边界变动。
