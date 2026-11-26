# 第①步复核：数值描述改进不等于局部方向识别完成

2026-11-16。用户要求逐步做扎实，并指出T3-P-4918本来就是折板。**本步未通过，后续阶段暂停推进。**

后续进展：本文保留发现问题时的诊断现场。T3-P-4918局部板段识别现已通过真实几何核验，案例状态更新为LOCAL_GEOMETRY_VERIFIED_GROUPING_PENDING；详见[后续验证](2026-11-16-local-plate-geometry-step1.md)。构件方向分组尚未接入，本文的整步未通过结论仍成立。

## 已检查及已改内容

1. 当前顶点等权方向对几何表示敏感：100×300×2000长方体的一条原直边增加20个共线点，8→28个唯一顶点，实体仍闭壳且形状不变，计算方向偏3.5304425704483258°。
2. 已实现全件表面面积矩描述，验证共线加点、面三角分片、刚体变换、孔环扣除。该修正只让**整件形状摘要**不受顶点密度影响，不意味着得到局部板段/构件主体方向。
3. 冻结T3的259件试跑输出全部12个方向邻域、258个整件方向摘要，1件无唯一方向（T3-P-6273/72806454，其最大两个面积矩特征值近相等）。保留全部成员、投影覆盖区间和空隙；前两组覆盖10946.831/2911.980 mm，第二组空隙3725.622 mm。第一组含133件、最大两两夹角8.249°；5°是各成员相对固定锚的窗口，不能声称组内两两平行或已空间连通。
4. 当前组源自整件方向，未完成几何事实→局部段方向，因此上述数目均为诊断，不是第一步验收成果。

## 用户指出的真实失败例

输入批次仍为`799a507e-6cde-4dad-8021-265e10789e90`，目标`T3-P-4918 / 72806741`。直接读取最终实体：

| 事实 | 本轮核对 |
|---|---|
| 主要板面组一 | F1/F2，相对距离29.999999999999 mm |
| 主要板面组二 | F3/F5，相对距离30.000000000343 mm |
| 两组主要面方向差 | 9.835918784278° |
| 建模属性辅助证据 | PolyBeam，PL30*900，三点路径；两段路径长1843.629/1181.217 mm |
| 全件面积矩方向 | [-0.000002083, 0.112456137, 0.993656690] |
| 错误使用 | 仅以全件方向作为一个方向邻域成员，未先保留两组局部板段事实 |

用户“折板”的人工确认与最终几何一致。PolyBeam和profile只辅助核对，不作为独立折板识别判据。每个面可为平面，但整件仍可折弯；PLANAR_SHELL_READY表示面壳可计算，不表示FLAT_PLATE。

归因：**几何特征提炼/局部方向接口缺失**。不是数据缺失，不需要重新采这件，也不能通过改变角度阈值或按编号/PolyBeam排除来掩盖。案例登记在[cases](../../cases/native-direction-folded-plate.json)，状态OPEN_NOT_ACCEPTED。

## 纠正与当前交付边界

- 保留表面面积矩计算作为整件摘要，输出WHOLE_PART_SUMMARY和localDirectionsState=NOT_ANALYZED。
- 明确stepAcceptance=NOT_ACCEPTED、bodyGroupingAllowed=false，诊断工具输出也携带该状态。不是已经完成折板局部识别。
- 原始最终实体、八个面和12个顶点都保留；问题是方向语义简化，不能以“没修改模型”作为识别正确的理由。
- 下一步先补几何事实到局部板段/延展段的契约。每段引用父Part ID和实体区域，再用于方向分组；折板不因分段而变成多个Tekla零件。
- 本轮没有继续运行新的全构件切片或主材判定。之前1500站结果属于旧代码版本的计算验证，不与本轮新方向摘要混用。

## 验证与文件

本轮9项方向计算/状态测试、14项既有切片测试及37项主材相关测试通过，共60项；未跑全库。这些测试只证明各自计算/状态契约，不能替代未完成的折板局部方向真实验收。t3-02实际输出NOT_ACCEPTED及bodyGroupingAllowed=false。

原始诊断在本worktree的`outputs/direction-group-step1-20261116/t3-01.json`。它生成于用户指出折板问题之前，不作为阶段通过文件。修正状态后的同范围诊断另存`t3-02.json`，不覆盖原文件。运行命令：

```powershell
$env:PYTHONPATH='src'
python tools/run_direction_group_audit.py --batch I:/zijinhuatekla/outputs/recognition-validation-20261114/t3-03 --assembly-id 72805757 --output outputs/direction-group-step1-20261116/t3-02.json
python -m unittest discover -s tests -p test_direction_groups.py
python -m unittest discover -s tests -p test_native_section_trial.py
python -m unittest discover -s tests -p '*main_material*'
```
