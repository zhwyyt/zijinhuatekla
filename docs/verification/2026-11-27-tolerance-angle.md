# 容差第 1 批：角度门槛

2026-11-27。对应[识别链收口设计](../design/2026-11-26-recognition-tolerance-and-layer-contracts.md)第 4 节第 1 步的第一批替换。代码基于 `0744a82`（容差配置模块）。基线见 [2026-11-27-tolerance-baseline.md](2026-11-27-tolerance-baseline.md)。

## 改动

9 个文件中的 0.01° 门槛改为引用 `zijinhua_tekla.tolerances`：

- `src/zijinhua_tekla/classifiers/`：`attachment_regions.py`、`final_arc_features.py`、`instance_directions.py`、`profile_body_sections.py`、`profile_corbel_roles.py`、`review_features.py`、`spatial_axis_candidates.py`
- `tools/`：`audit_instance_geometry.py`、`run_section_main_material.py`

面平行、同向用 `PARALLEL_COS` / `PARALLEL_SIN`（0.1°）；矩形直角用 `RIGHT_ANGLE_DEG`（90° ± 0.1°）；切割平面与最终面对应用 `CUT_FACE_DEG`（0.1°）；折板判定由“转向 > 0.01°”改为“转向 ≥ `FOLD_TURN_DEG`（0.1°）”。

改完后批跑链上没有残留的 0.01° 门槛。链外仍有两处，本批不改：`tools/curved_cad_trial.py` 是 OCP 试验脚本；`src/zijinhua_tekla/classifiers/local_plate_geometry.py:9` 的 `ANGLE = 0.01` 只经 `analyze_local_direction_groups` 被审计脚本 `run_local_direction_group_audit.py`、`run_local_plate_geometry.py`、`planar_cad_trial.py` 调用，批跑用的 `group_instance_candidates` 不经过它。首轮搜索只匹配内联写法，漏掉了这类裸常量，已补查。

补查时还查到一批余弦写法的角度门槛，本批同样不改：`plate_joint_roles.py`、`section_plate_roles.py:201`、`reports/assembly_part_roles.py:156` 中的 `abs(dot) > .9999` / `< .9999`（约 0.81°），以及 `plate_joint_roles.py:378` 的 `abs(up@n) > .001`（约 0.057°）。这三个模块只经 `cli.py` 的 `export_part_roles` 调用，不在批跑链上，也没有引用 `tolerances.py`。`1e-6` 一类常量是防数值退化的保护，不属于工程判定容差。长度门槛（0.1 mm）留到下一批。

## 单测

`PYTHONPATH=src python -m unittest discover -s tests`：433 项通过，跳过 14 项，与模块提交后相同。

## 冻结回归集

`tools/regression/run_frozen_sets.py`，结果在 `outputs/tolerance-steps/angle-regression/`，全部 PASS。

| 回归集 | 对照 | 差异 |
|---|---|---|
| 3GL-241（H）和两个 2YPGL-5（BOX），99 件 | 11-23 冻结台账 | 0 |
| T3-5GKZ-10、T3-5GKZ-2（BOX）和 T3-6GL-199（H），511 件 | 11-23 冻结台账、11-18 验收台账 | 0 |

## 564 构件整批

输入从 `batch-before/` 复制，按 `geom → interfaces → axes → body → publish` 重跑到 `outputs/tolerance-steps/angle-batch/`。五个阶段返回码均为 0（11:35–11:47）。24163 个文件中 389 个内容不同，没有缺失或多出的文件。结构化比对存于 `outputs/tolerance-steps/angle-batch-diff.txt`。

**判定结论**：有差异的台账里，所有零件的 `(state, role)` 都没变。

**上游变化**

| 层 | 变化 |
|---|---|
| 几何证据 | 117 件有变化。35 件外边界由“4 点外边界”改判为“矩形”；一批面角色由“切割邻接的残留板边”改为“原形边界”，特征数相应减少 |
| 方向与分组 | 部分候选方向合并（候选数减 1 或 2），区间有零点几毫米漂移；T3-4GL-34 换了锚定候选，面编号重排 |
| 特征 | 仅 46190131（T3-P-2939，T3-4GL-34）：剖口由“待复核”改为“有剖口”，F0/F5 切深 10、退让 40、钝边 12 mm |
| 台账 | `reason` 65 件（仅零件号顺序）、`observations` 17 件、`hits` 5 件、`profileEvidence` 1 件；`sectionsSha256` 34 份；`bodySegments`、`frames` 仅 T3-4GL-34 |
| 汇总 | 仅 T3-4GKL-10 的零件号顺序不同 |

**逐项核对**

- T3-4MJJG-1 / 47365898：角钢截面 75×75×5 原来只在 0–2 站确认，现在 0–4 站全部确认，状态与角色不变。
- T3-4GL-34：主轴原有约 0.04° 的假倾斜（z 分量 -0.00069），现为水平。三块下翼缘沿主轴实测首尾相接，间隙由 -0.010 / 0.008 mm 变为 -0.002 / -0.000 mm。站点由 144 个增至 167 个，新增的都在段交界附近。H 型、5 件主材、各件角色不变。
- T3-P-2939：T3-4GL-34 台账有上述变化，T3-4GL-37、T3-4GL-38 台账逐字节相同。

## 已知问题

- **站点覆盖长度**：`run_section_main_material.py:406/412` 用首末站点位置作主体段起止和段长，`run_frozen_main_material.py:140` 把段长相加作成员长度。段交界的一个站距和两端内缩都不计入。T3-4GL-34 改前为 12800（站距 100 mm），改后为 12996（交界加密到约 2 mm），实际整长约 13000 mm。改容差前就存在，属于报告口径，不影响判定，留待第 4 节第 3 步处理。
- **46190131 区段 5 法向翻转**：改后区段 5 的板法向由 -z 变为 +z，并带 0.016° 偏斜，与区段 1 朝向不再一致。在 0.1° 门槛内，不影响判定。
  - 原因：区段 5 上表面 F4 法向为 `[0.000347, -0.000283, 1.0]`，偏斜约 0.016°。旧门槛 0.01° 下 F4 不在 `parallelFacesAtControlMidstation` 里，区段只有底面 F7；新门槛 0.1° 下 F4 进入候选。F4、F7 的厚度偏差为 0.113384 / 0.113385 mm，只差 1e-6 mm，实为并列。`instance_directions.plate_normal` 取偏差最小者，选中 F4，并直接返回该面自身的法向（含正负号和偏斜），没有统一朝向。
  - 0.113 mm 来自 F4 的倾斜：区段实测厚 22.113，profile 为 22。按 1.2 节“厚度吻合 ≤ max(1 mm, 5% t)”应直接通过；代码中仍是 `error <= .1`（`instance_directions.py:77`），属于长度门槛批次。
  - 下游核实：`spatial_axis_candidates.py:130`、`run_section_main_material.py:83/308`、`run_frozen_main_material.py:79` 均对点积取绝对值；`run_section_main_material.py:80/484/510/521` 只看法向个数或有无；`member_structural_role.py:552/657` 读的是另一套 `plateNormal`。正负号不参与判定。
- **旧代码静默导入**：本机 Python 以可编辑方式安装了旧目录 `I:\tmp\zijinhuatekla-part-drawing-engine` 的 `zijinhua_tekla`。不设 `PYTHONPATH=src` 时会运行旧代码且不报错。本批起各模块导入 `tolerances`，旧目录没有该模块，漏设时会直接报导入错误。
