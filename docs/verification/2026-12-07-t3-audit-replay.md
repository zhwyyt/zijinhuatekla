# T3 实际字段、函数职责与契约对照

2026-12-07，识别源码取自 feat/t3-main-material 工作树（HEAD 0bdee09，含未提交改动）。下表的实测为本次运行。输入取自 I:/zijinhuatekla/outputs/ownership-callers-20261207，历史参考值来自其中已保存的逐件台账。实验输出在临时目录生成，原批次只读。

## 数据和代码怎么取舍

|范围|本次证据|处置意见|
|---|---|---|
|L1 选择与采集|主目录工作树的 tools/tekla2017_recognition_exporter/Program.cs 中 Main 调 ExportRecognition，选择检查也进入这个函数，焊缝补采单走 ExportWeldContext。混合柱 batch/manifest.json 的 93 个 files 引用逐份计算 SHA-256，93 份相符。当前 recognition-exporter-build/TeklaRecognitionExporter.exe 与批次的 exporterBinarySha256 相同（a8fe464473c6ca67e8ddfd5c15cfb7f432d7c4680b4cd66a039d3e0f50f41b4d）。|保留源实例、清单和二进制指纹以复现来源。源码与二进制之间的可重复构建另需证明。|
|L2 单件、L6 方向|T2-3GKZ-12 全部 90 个实例的 localGeometry 与方向文件中相应实例记录逐字段相等。逐件移除 localGeometry、保留原始面后，instance_directions 对 90 件均交空方向及重建提示。遇空实材段时它还会过滤该段并留下段号和原因。|单件事实保留一份。方向副本可评估改用实例引用加局部段选择及问题记录。保留方向消费函数的身份校验和缺项处理；迁移前检查独立方向输入、已有缓存及渲染消费者。|
|L3 关系到 L6|混合柱冻结关系原有 0 个 issues、0 个 unavailableParts。保持成功关系列表原样，单独为 284234957/284234973 追加一条带标记的诊断，再运行 run_spatial_axis_trial.run。候选的关系文件摘要改变，各构件内容完全相同，标记消失。|已实测诊断字段丢失。保留实例对与失败原因的引用，让依赖该对接续的判断能区别未测与已排除。本实验只隔离诊断传递，没有模拟接触边消失，不作主材错判证据。|
|L3 焊缝声明副本|同一构件在 L6 的 modelWelds 逐条等于 L3 的 167 条 weldDeclarations。按字段名搜索 src、tools、tests 只找到候选写入处。|保留 L3 原始声明；L6 副本列为可改引用候选。核对动态、外部审阅和导出用途后再移除。候选摘要可能随迁移变化。|
|L4 加工特征|通过正式 collect_features 使用的 review_features.part_features 逐件去掉 finalFaces，混合柱 90/90 份完整返回值仍与冻结 features.json 对应实例一致。单删 geometryFeatures.thicknessCuts、保留 finalFaces 后，90/90 的剖口均待复核。|保留成品切割事实和 L4 命名函数。原始面可从这个消费者的入参中省去；切片、渲染、其他消费者单独核对。|
|L5 业务类型|publish_current.py 在发布时读构件前缀配置。混合柱冻结汇总的业务类型待核，同时列出 11 件主材；读取网页内嵌实例数据，90 个实例的状态与台账逐 ID 相同。|保留业务类型与截面名称的各自语义。只给依赖类型的消费者传配置，主材成员无需从编号补判。|
|L7 与 L8|run_section_main_material.run 的 identify_body 先定 MAIN 实例，然后 describe_body 命名。发布前对 MAIN 和各段集合做相等检查。下表实测两种命名输入。此后代码仍用“箱体外壁/翼缘”标签决定是否对其他待核件调用 attachment_evidence，后者读 finalFaces 并投影、相交。|保留成员判定、命名及集合校验；待核件的几何测量应归事实生产者。“MAIN 不变”与“其他件待核状态不依赖命名”须分别验收。|
|L7 台账字段|referencePlaneToleranceDeg 固定写 20，按字段名搜索 src、tools、tests 仅见写入。|旧字段退役候选；先核对独立报表、历史 schema 和外部消费者。该常量写入台账无法证明实际以 20° 判定。|
|附件、牛腿、承托架|T3-4GKL-11 的 85 件角色文件经当前 support_brackets.recognize 重算，与冻结承托架整份 JSON 相同（1 组、16 道、33 个成员）。仅移除附件 bodySideRelations 后，输出缺相对主材侧面关系的状态。用同一真实几何和空附件路径调用独立牛腿导出，得到 FileNotFoundError，缺 T3-4GKL-11.json。另直接读取 511 件冻结角色，有 11 个牛腿单元，属已存结果。|保留支承关系及 group_supports 业务分组；附件阶段对每构件交付成功或待核，牛腿入口应能分别识别上游明确待核与文件意外丢失。两种情形处理不可混用。|

## 主材与命名的隔离实验

以各批 work/0 的 geo.json、dir.json、membership/axis.json 和 slice.json 为输入，临时目录先调用当前 run_section_main_material.run；再仅在进程内将 name_plate_segment 的返回改为“截面待核、各已定成员均标主体板”，保留原成员和完整其他判断。以 partId 比较正常运行与冻结台账的逐件状态，再比较两次运行的状态和各段起止站位、实例集合。无拼板命名的型材用作对照。

|构件|核对实例|正常 MAIN|正常状态与冻结一致|改名后状态变化件数|改名后分段边界和成员|
|---|---:|---:|---|---:|---|
|T2-3GKZ-12|90|11|是|0|一致|
|T2-5GL-21|40|1|是|0|一致|
|T3-4GKL-11|85|1|是|0|一致|
|T3-4GL-65|145|1|是|0|一致|
|T3-3HXZ-6|19|5|是|0|一致|

混合柱正常结果为三段，各 7、7、4 个实例，名称分别为带翼缘十字、拼板（截面类型待定）、BOX。分段成员有重合。解压冻结切片与轴证据，切片摘要与台账相符，轴摘要与切片相符。该对照只验证五个输入下的稳定性；截面名称是否符合实物另看人工结论。

## 规则结论与保留范围

- **明确越界。** 主材清单的 attachment_evidence 和箱内构造的 section_findings 在解释端直接测有限面重叠、空腔距离或覆盖。分层契约 §2 把这些测量归给事实生产者。业务判定可以保留，先确认上游已有量和所需量的几何语义，再改调用。
- **规则依据待核。** attachment_evidence 中重叠面积大于 0.01 才返回该见证，section_findings 中部分隔板见证依赖边界覆盖及点积阈值。分支改变结论，不能只因数字小便当作舍入保护。需核对这些具体用途是否获确认；缺书面来源不足以推断是谁擅自添加。候选轴分量支持差与主体连续长度也是不同测量，不直接套同一容差。
- **焊缝旁证。** section_findings 的横向内隔板分支以实际边界与贴合宿主计算支持，焊缝 ID 附在结果里。此处可保留证据说明；本次检查覆盖这个分支，其他用途需分别追踪。
- **保留或精简的证据界线。** 以上“可改引用”和“退役候选”均未授权直接删除。已有 45 项函数调查可作索引。其他 T3 可达函数仍须逐项列出实用职责，补齐没有覆盖的失败分支、外部消费者和规则来源。全量精简尚未验收。

[分层契约](../design/2026-11-26-recognition-tolerance-and-layer-contracts.md) · [几何函数调用及覆盖情况](2026-12-07-geometry-function-callers.md) · [调查计划](../design/2026-12-07-t3-global-audit-plan.md)
