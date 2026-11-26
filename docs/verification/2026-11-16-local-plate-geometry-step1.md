# 第①步前置验证：T3-P-4918局部板段

2026-11-16。结论：**单件局部几何验证通过，构件方向分组仍未验收。**本轮没有继续主轴选择、批量切片、主材或工序判定。

## 输入与可复现来源

- 原始批次：`I:/zijinhuatekla/outputs/recognition-validation-20261114/t3-03`，batchId=`799a507e-6cde-4dad-8021-265e10789e90`。
- TARGET实例：72806741，零件编号T3-P-4918，原始文件`parts/72806741.json`。
- 原始文件SHA256：`3aa2b042904a6a564efdb4adadce97f54bf9c694f08fae69300798397bbcc65d`。运行器核对manifest摘要、GLOBAL坐标、mm单位及实例身份。
- 当前工作区产物：`outputs/local-plate-geometry-step1-20261116/t3-p-4918-01.json`。含原始/manifest摘要、实现文件摘要、运行库版本和完整判断证据。outputs不入库。
- 可入库最小几何回归：[真实样例](../../tests/fixtures/local_plate_geometry/t3-p-4918.json)，保留原始最终面及准备函数所需的最少元数据；算法不读取人工期望标签。
- [设计](../design/2026-11-16-local-plate-geometry-step1.md)、[算法](../../src/zijinhua_tekla/classifiers/local_plate_geometry.py)、[运行器](../../tools/run_local_plate_geometry.py)、[测试](../../tests/test_local_plate_geometry.py)。

## 实际结果

| 项目 | 最终实体计算结果 |
|---|---|
| 形态 | FOLDED_PLATE_GEOMETRY；2个局部板段，1个同件折转关系 |
| 厚度 / 延伸宽度 | 30.0 / 900.0 mm |
| 两段方向变化 | 9.835918751°，业务显示9.84° |
| 第一段原始板面 | F5 / F3 |
| 第二段原始板面 | F2 / F1 |
| 两侧截面原始面 | F4 / F6 |
| 第一段两侧边长度 | 1178.636011 / 1181.217391 mm |
| 第二段两侧边长度 | 1841.047521 / 1843.628901 mm |
| 几何中点折线段长 | 1179.926701 / 1842.338211 mm；不是中性层长度或展开长度 |
| 完整棱柱核对 | 全部8面归属；两端区域一致；全部侧面边界偏差最大约8.03e-7 mm |
| 等厚折线带重建 | 边界偏差约4.04e-7 mm，截面面积差约0.000945 mm² |

表中保留较多小数仅用于复现数值残差；业务几何精度仍为0.1 mm、0.01°。

先由原始面验证实体沿固定宽度方向延伸，再由真实截面验证两侧链等厚、成对平行、存在折转且完整重建。由此得到局部板段，不依赖PolyBeam、PL30*900或零件编号。原始几何保留；重建几何只作核验和局部区域解释，不回写模型。

每段保留原始面引用、有限区域、板面法向、路径方向及宽度方向。相邻段以同一父零件的几何折转关系连接，共享分界范围随结果保存。它们仍是一个Tekla零件，也没有新增装配焊缝或加工分件。

## 验证证据

14项局部几何测试通过，包括：平板、带孔平板、平面轮廓倒角、两段/多段折板、变厚反例、厚度坡口反例、方板方向不唯一、建模名称/类型/规格独立性、刚体变换、面三角分片、缺面拒绝，以及两个真实折板测试。

真实回归独立把两个局部板段投影回原始F4/F6区域：覆盖完整、无重复材料面积；并以F1/F3原始法向核对折转角。反转面顺序、环顶点顺序后局部方向保持一致。

相关方向9项、切片14项、既有主材37项均通过，加本层14项共74项。**没有运行全库，也没有验证全部259件的局部几何覆盖率。**

```powershell
$env:PYTHONPATH='src'
python tools/run_local_plate_geometry.py --batch I:/zijinhuatekla/outputs/recognition-validation-20261114/t3-03 --part-id 72806741 --output outputs/local-plate-geometry-step1-20261116/t3-p-4918-01.json
python -m unittest discover -s tests -p test_local_plate_geometry.py -v
python -m unittest discover -s tests -p test_direction_groups.py
python -m unittest discover -s tests -p test_native_section_trial.py
python -m unittest discover -s tests -p '*main_material*'
```

运行器拒绝覆盖已有输出；复跑时更换新输出文件名。

## 剩余边界

本轮支持可完整核验的平板和等宽等厚锐折板。圆弧弯曲、折板面上的孔洞、变宽/变厚、分叉或破坏完整棱柱/等厚条带的坡口不保证识别；不能满足或存在多解释时保留UNRESOLVED/AMBIGUOUS，不退回平均方向冒充成功。形态成立也不自动证明采用折弯工艺。

下一步仅处理局部段接入方向分组：明确成员引用局部区域、父实例及各自跨度，并审计未决实例和重复统计。`bodyGroupingAllowed=false`保持，旧全件面积矩仍只是摘要。**尚不能认定构件主轴、主材或整步方向分组已完成。**
