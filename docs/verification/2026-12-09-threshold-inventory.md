# T3 识别链阈值与硬编码数值清单

日期：2026-12-09 · 分支 `feat/t3-main-material` · 对照[容差契约 §1](../design/2026-11-26-recognition-tolerance-and-layer-contracts.md)和 `src/zijinhua_tekla/tolerances.py`

## 范围与方法

扫描对象是 T3 链的源码：`geometry_facts/`、`interpretation/`、`t3/`，T3 用到的 9 个 classifiers（`section_main_material`、`body_membership`、`profile_body_sections`、`attachment_regions`、`profile_corbel_roles`、`plate_joint_roles`、`section_plate_roles`、`splice_plates`、`review_features`），以及 `reports/profile_corbels`、`reports/support_brackets`。旧 bundle 主线已冻结，不在范围内。

用语法树找出所有参与比较、作为默认参数或作为模块常量的数值字面量，共 208 处，再逐条看上下文。

- **不列入：**
  - 45 处是 1e-5 以下的数值保护，用于防除零或舍入。契约规定这类保持不变。
  - 计数或格式类：矩形 4 边、L 形 6 角、取整 6 位、每 1000 件打印一次进度、正则中的 4 个尺寸等。
- **其余**按处理方式分为 A–F 六类。行号对应提交 `276c04a`，路径相对 `src/zijinhua_tekla/`。之后 T3 判定模块由 `classifiers/` 移到 `t3/judge/`，文中 `classifiers/X` 即现在的 `t3/judge/X`。

契约的基本规则：0.1 mm / 0.01° 是测量与记录精度，不能作为判定门槛。判定只能用工程容差：同面 1 mm、接触 3 mm、平行 0.1°，等等。

## A. 契约已给出数值，代码仍用 0.1 mm（12 处）

这一类不需要新的业务口径，只需要你同意按契约改。每改一处都会改变判定结果，改前应按项回放，统计受影响的实例。

| 位置 | 判断内容 | 现值 | 契约项 | 契约值 |
|---|---|---|---|---|
| `geometry_facts/single_part.py:246` `separation` | 切割体与材料是否分离 | 净距 > 0.1 mm | `CUT_SEPARATION_MM` | > 1 mm |
| `geometry_facts/single_part.py:174` `plane_cuts` | 切割平面是否对应某个最终面 | 距离 ≤ 0.1 mm（角度已用 0.1°） | `CUT_FACE_MM` | ≤ 1 mm |
| `geometry_facts/single_part.py:207` `short_round` | 同上，用于短圆柱 | 距离 ≤ 0.1 mm | `CUT_FACE_MM` | ≤ 1 mm |
| `geometry_facts/single_part.py:310` `face_roles` | 面角色同向同高 | 距离 ≤ 0.1 mm | `CUT_FACE_MM` | ≤ 1 mm |
| `geometry_facts/part_relations.py:161` `stacked_faces` | 两板面同层叠放 | 偏差 ≤ 0.1 mm | `COPLANAR_MM` | ≤ 1 mm（12-07 架构表已指出） |
| `geometry_facts/single_part.py:203` `short_round` | 圆柱面半径吻合 | 偏差 ≤ 0.1 mm | `radius_fit_mm` | max(0.5 mm, 1% R) |
| `geometry_facts/single_part.py:350` `contour_corners` | 整圆倒角半径吻合 | 偏差 ≤ 0.1 mm | `radius_fit_mm` | max(0.5 mm, 1% R) |
| `geometry_facts/single_part.py:375,377` `contour_corners` | 倒角圆弧拟合 | 偏差 ≤ 0.1 mm | `radius_fit_mm` | max(0.5 mm, 1% R) |
| `geometry_facts/installed_eye.py:15` | 吊耳板厚与模板一致 | ≤ 0.1 mm | `thickness_match_mm` | max(1 mm, 5% t) |
| `classifiers/plate_joint_roles.py:22` `lifting_match` | 同上（旧实现，待迁移） | ≤ 0.1 mm | `thickness_match_mm` | max(1 mm, 5% t) |
| `geometry_facts/joint_lands.py:186` `opposing_cut_root` | 缝根两端在同一面上 | 偏差 ≤ 0.1 mm | `COPLANAR_MM` | ≤ 1 mm |

## B. 契约有对应项，但口径需要你确认（4 组）

| 位置 | 现状 | 问题 |
|---|---|---|
| `classifiers/profile_body_sections.py:97`；`t3/l7_l8_material.py:126,187` | 主材候选的支持长度相差 ≤ 0.1 mm 视为并列 | 契约规定并列阈值为 max(10 mm, 1%)（`main_length_tie_mm`，目前只有测试在用），但并列后"按确定顺序选出"的顺序契约写明待定。需要先定顺序才能改。 |
| `geometry_facts/body_form.py:126,140,174`；`geometry_facts/curved_path.py:162` | 主材轴线转角 > 5° 才算折点 | 契约 `FOLD_TURN_DEG` = 0.1° 是"折线路径算折板"。轴线折点是否适用同一规则，需要确认。若同一规则，5° 应改为 0.1°。 |
| `geometry_facts/internal_plate_sections.py:44` | 箱腔分格时，接头 `gapMm` ≤ 0.1 才算闭合 | 闭合应该用接触 3 mm（`CONTACT_GAP_MM`）还是同面 1 mm，需确认。 |
| `geometry_facts/internal_plate_sections.py:58`；`geometry_facts/sections.py:386,506,596` | 板与壁、板与肋距离 ≤ 0.1 mm 算贴合或相连 | 同上：贴合判定对应接触 3 mm 还是同面 1 mm。 |

## C. 方向判断，契约没有对应项

契约只规定了"平行 0.1°"。下面这些是判断"大致沿轴、大致垂直、大致相对"的分类角度，用余弦或角度硬写，数值各不相同。下表括号里是换算后的角度。

| 含义 | 位置与现值 |
|---|---|
| 沿轴或平行（夹角小于括号值） | `attachment_regions.py:25` 0.9 (25.8°)；`attachment_regions.py:83` 0.9；`instance_geometry_facts.py:197` 0.9；`profile_attachments.py:203` 0.9；`profile_attachments.py:182` 0.866 (30°)；`attachment_regions.py:80` 30°；`profile_attachments.py:195` 0.94 (20°)；`internal_plate_sections.py:34` 0.94；`profile_attachments.py:227` 0.99 (8.1°)；`single_part.py:225` 0.99；`profile_end_interfaces.py:89` 覆盖 ≥ 0.99（面积比，不是角度）；`profile_attachments.py:252` 0.996 (5.1°)；`splice_plates.py:40` 0.999 (2.6°)；`section_plate_roles.py:45` 0.9999 (0.8°)；`panel_support.py:46` 0.98 (11.5°)；`profile_attachments.py:137` 5°；`axis_support.py:138` 5°；`sections.py:592` 5°；`profile_attachments.py:257` 0.7 (45.6°)；`profile_junctions.py:15` 45° |
| 大致垂直（偏离 90° 不超过括号值） | `section_plate_roles.py:40,41` 0.2 (11.5°)；`internal_plate_sections.py:36,74,86` 0.2；`splice_plates.py:65` 0.2；`profile_attachments.py:139,227` 0.1 (5.7°)；`profile_attachments.py:257` 0.09 (5.2°)；`panel_support.py:24` 0.35 (20.5°)；`single_part.py:365` 0.001 (0.06°)；`installed_eye.py:26` 0.001；`plate_joint_roles.py:31` 0.001 |
| 面相对（反向，夹角小于括号值） | `attachment_regions.py:37` −0.98 (11.5°)；`joint_lands.py:198` −0.98；`internal_plate_sections.py:148,149` −0.94 (20°)；`installed_eye.py:26` −0.9999 (0.8°)；`plate_joint_roles.py:31` −0.9999；`profile_attachments.py:198` −0.1（两方向夹角 > 95.7°） |
| 方向分组窗口与纵向板 | `directions.py:19,64` 5°；`sections.py:419` 20° |

## D. 面积门槛 0.01 mm²，契约没有对应项

12-07 架构表已指出这个数值"授权依据尚缺"。它用来判断重叠或剩余面积"是否存在"，实际作用接近数值保护，但单位是 mm²，量级可能太小。

位置：`attachment_regions.py:16,17,40`；`internal_plate_sections.py:29,53,56`；`joint_lands.py:61`；`part_relations.py:164`；`profile_junctions.py:43,61,92`；`panel_support.py:41`（向量模长 < 0.01，属于数值保护）。

## E. 比例与尺寸类业务门槛，契约没有对应项

| 位置 | 判断 | 现值 |
|---|---|---|
| `body_form.py:10` `section_span_varies` | 截面宽度沿轴是否变化 | 差值 > max(5 mm, 2%) |
| `sections.py:207` `strip_facts` | 是否为条板 | 长 ≥ 2 倍宽，实材面积 ≥ 90% 包络 |
| `sections.py:257` | 角钢两肢是否等长 | 差 ≤ 0.1 mm |
| `section_plate_roles.py:46` `compound_ribs` | 纵肋根部接触足够 | 接触面积 ≥ 0.75 × 根部厚度 × 伸出长度 |
| `internal_plate_sections.py:125,126` | 内板覆盖箱格 | 覆盖 ≥ 85%，溢出 ≤ 2% |
| `internal_plate_sections.py:135,136` | 内板边与箱格边接触 | 长度比 ≥ 10%，缓冲 0.2 mm |
| `hole_dimensions.py:192` `_slot` | 长圆孔端部为圆弧 | 弧伸出 ≥ 0.9 R |
| `panel_support.py:46` | 支承覆盖板长 | ≥ 98% |
| `profile_attachments.py:267` | 腹板贴合重叠 | ≥ 70% |
| `profile_attachments.py:189` | 分支伸出与偏移 | 偏移 ≥ 伸出 / 2 |
| `attachment_regions.py:37,45` `end_witnesses` | 端部见证搜索余量 | 10 mm（该函数只有测试在调用） |
| `hole_sites.py:136` `SITE_MATCH_MM` | 螺栓孔位与实体孔口匹配 | 0.1 mm |

## F. 0.1 mm 区间余量与退化判断

这些用 0.1 mm 做"端点吸附"或"长度是否为零"：区间包含 ±0.1、长度 > 0.1 才算有效边、两截面豪斯多夫距离 ≤ 0.1 视为相同等。它们处在测量精度量级，作用接近数值保护，但契约规定 0.1 mm 不作门槛。

主要分布：`sections.py`（含模块常量 `PLANE_TOL = 0.1`，被 `curved_path`、`planar_shell`、`final_arc_features`、`single_part_features` 共用）、`body_occupancy.py`（7 处）、`axis_support.py`（6 处）、`single_part.py`（6 处）、`splice_plates.py`（4 处）、`internal_plate_sections.py`（3 处）、`profile_junctions.py`（2 处）、`instance_geometry_facts.py`（2 处）、`t3/l1_source.py`（3 处原生表示残差），以及模块常量 `single_part_features._MM = 0.1`、`profile_corbel_roles.TOL_MM = 0.1`。另有 `section_main_material.py:35`、`t3/publish.py:67`、`body_membership.py:85` 三处是"长度大于 0"的判断。

## 处理结果（2026-12-09，用户确认后）

- **C–F 类：已登记，数值不变。** 两遍替换共 142 处字面量，全部改为引用 `tolerances.py` 中"Provisional thresholds"一节的命名常量，每处按文件、行号、数值和出现次数核对。归属清单中 4 个登记函数的摘要已更新，登记的几何操作不变。三批回放逐字节一致，只有 `native.json` 记录的源码摘要不同。全套测试 519 项通过。
- **B1 主材并列：已登记为 `MAIN_SUPPORT_TIE_MM = 0.1`，暂不切换。** 契约规定的值是 `main_length_tie_mm`，但契约没有定并列之后按什么顺序取舍，定下来之前无法切换。
- **B2 轴线折点：试改后已撤回。** 4 处判定按契约改为"转角 ≥ `FOLD_TURN_DEG`（0.1°）"，用 511 件回归和 T2-5GL-21 批次回放，结果有两处变化：
  - T3-5GKZ-10 经 12-04 人工确认的"折线，1 个折点，9.844°"变为"未知"。`_box_wall_turn` 检查其他箱段中心线是否另有转折，实测中心线的偏差超过 0.1°，转折识别因此放弃。
  - T2-5GL-21 圆弧与直段相接处 0.306° 的偏差被计为 1 个折点，主材形态由"未知"变为"折弯"。

  这项改动没有提交，暂保留 `AXIS_BEND_DEG = 5.0`。中心线直线度判定与路径折点判定需要分开定口径。
- **B3/B4 闭合与贴合：按用户意见暂缓。** 建模时焊缝本身留有间隙，再加上误差，不宜用单一数值判断，后续改为从零件关系推断。目前已登记为 `JOINT_CLOSED_GAP_MM`、`PLATE_TOUCH_MM`，值仍为 0.1。
- **A 类：未改。** 留到细调阶段处理。
- **顺带发现的问题：**
  - `classifiers/section_main_material.py` 的 `trace_body_sections` 引用了未定义的变量 `last`（pyflakes 报告），改前就存在。该函数只有测试在调用。
  - 用 `tools/regression/run_frozen_sets.py` 回归时，T3-5GKZ-10 与 11-18 参考清单有 12 处不同，99 件样本的 T3-3GL-241 有 21 处不同。用整理前的提交 `a641567` 跑出的台账逐件相同，这些差异与本次整理无关。

## 建议的处理顺序

1. **A 类**：契约已确认数值。建议逐项改为契约常量，每项先回放三个冻结批次和 511 件批次，统计变化的实例，再交你确认。
2. **B 类**：需要你先给口径，尤其是主材并列后的选取顺序，以及轴线折点是否沿用 0.1°。
3. **C–F 类**：没有业务依据可改。建议先做一件不改结果的事：把这些数值按含义起名，登记到 `tolerances.py`，比如"沿轴判定角""面积存在下限""端点吸附余量"。同一含义的不同数值（如沿轴判定的 0.9、0.94、0.99）会因此暴露出来，再由你逐组决定是否统一、取什么值。
