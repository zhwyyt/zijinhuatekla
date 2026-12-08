# 识别契约与实现核对

2026-11-30，在 `feat/t3-main-material` 的 `0bdee09` 上核对设计和现有调用。范围为文档和代码静态检查。

| 核对项 | 现状 | 落实时的验证 |
|---|---|---|
| 单件几何的生产者 | [方向计算](../../src/zijinhua_tekla/classifiers/instance_directions.py)中的 `plate_normal` 和[折板剖口](../../src/zijinhua_tekla/classifiers/review_features.py)中的 `_folded_bevel` 分别从候选面选取板面。 | 缺少已确认的板面引用、仍有原始候选面时，下游应指出局部缺项；有引用时核对实际使用的面 ID。 |
| 模型焊缝的用途 | [接头角色](../../src/zijinhua_tekla/classifiers/plate_joint_roles.py)中的 `welded_edge_backing` 在缺少模型焊缝时跳过候选，`backing_seam` 也检查焊缝记录。 | 保持几何不变，分别移除焊缝和改为错误端点；核对几何关系、角色依据及模型声明各自的状态。 |
| 对 AI 的项目指引 | 根目录 [AGENTS.md](../../AGENTS.md) 指向[分层设计](../design/2026-11-26-recognition-tolerance-and-layer-contracts.md)，要求变更前核对字段归属、验收时沿入口核对调用。分阶段设计和角色拓扑设计已同步焊缝口径。 | 现有实现仍须迁移；本轮未运行识别算法或契约测试。 |

## 沿实际入口核对事实的交接

本轮在 `feat/t3-main-material` 上检查 11 月批跑及单独的零件角色入口。批跑由 [offline.py](../../tools/batch/offline.py) 编排；[geometry_stage](../../tools/batch/run_batch.py) 先调 `explain`，随后将同一实例传给方向模块；[collect_features](../../tools/batch/publish_review.py) 从几何文件读回该实例。角色由 [export_part_roles](../../src/zijinhua_tekla/reports/assembly_part_roles.py) 单独运行。下表区分当前字段所表达的含义和消费它的具体调用。

| 单件事实 | 现有生产者与字段 | 实际消费者与缺口 |
|---|---|---|
| 身份、来源、坐标与有限材料 | [explain](../../tools/audit_instance_geometry.py) 交出 `id/guid/assembly/sourceSha256/frame/finalFaces`，面、环和顶点可按实例引用。 | 特征与方向均按实例读取。原始面可供跨件求交；仅有面的法向，仍缺少该面属于哪个局部段、是否为宽面的结论。 |
| 基本形态与路径 | `base_form` 交出 `family/base/segments`；Beam 的直板/H 型入口仍依赖规格前缀。 | `part_features` 读取族别，又按规格及跨度判断弧形板带能否当平板；发布调用还单独改写弯折箱型材的形态文字。应区分成品几何的判定、建模声明及展示名称。 |
| 折段、宽面与厚度方向 | `local_segments` 写入控制点、段长及穿过段中站的候选面。11 月 18 日冻结几何中的 11 件折板共 29 段，每段都只有 `kind/controls/lengthMm/parallelFacesAtControlMidstation` 四个键。 | [instance_directions](../../src/zijinhua_tekla/classifiers/instance_directions.py) 重新挑面、量厚；[折板剖口](../../src/zijinhua_tekla/classifiers/review_features.py) 依据路径和坐标架再挑两侧板面。在另一个角色入口，[plate_data](../../src/zijinhua_tekla/classifiers/plate_joint_roles.py) 用最大面的法向投影全件求厚，[牛腿模块](../../src/zijinhua_tekla/classifiers/profile_corbel_roles.py) 也取最大面法向。 |
| 面内方向、有效跨度与支撑范围 | `segments[].lengthMm` 是路径控制段长；带材料依据的 `regionId/plateNormal/candidates/intervalMm/spanMm/limitPoints` 当前由方向程序另行生成。 | [group_instance_candidates](../../src/zijinhua_tekla/classifiers/local_direction_groups.py) 重切已有分段，并用投影核对上游区间；变换到同一组方向后的共同覆盖是构件级新量。局部跨度校验、组内共同覆盖与重新确定单件方向应分别处理。 |
| 完整外轮廓、切角及圆弧 | `finalFaces` 保留面环；`outline` 是最大面外环的文字，另有 `contourCorners/exteriorAndHoleArcFits/clippedRounds`。 | `_shape` 自行投影、合并面环，重新判断成品外形。最大面的文字不能代替整件投影外轮廓，迁移需保留实际边界。 |
| 孔槽与螺栓孔要求 | `openings` 保留孔壁、两端环、外形描述、中心和贯通状态；`boltGroups` 独立保留模型声明。 | `_holes` 已读取孔环；它从形状文字解析尺寸，结合螺栓轴线做逐件归属、去重和定位。匹配时保留“实体已有孔”和“螺栓组要求孔”两种来源。开口邻面不唯一及螺栓目标异常目前仍可能使整个实例跳过几何输出。 |
| 斜切、成形和剖口 | `faceRoles/planarOperations/booleanOperations`、局部法向和弧形记录保存最终面及建模来源。 | `_plate_bevel/_folded_bevel/_profile_bevel` 另选局部厚度方向或截面，重新求切深、退让等。发布页默认也能调用 `part_features`；当前批跑通过运行时替换让它读取缓存。 |

### 跨件关系、主材与角色

- [构件候选轴](../../tools/run_spatial_axis_trial.py) 保留模型焊缝参与实例及有限面见证，两者可分别追溯。[主材批跑](../../tools/run_frozen_main_material.py) 优先试一般主体；在失败时仍会尝试按 BOX、H 和整体型材分别取成员，并将模型焊缝与螺栓关系汇入备用截面路径。该路径的影响量尚未由本轮试验测定。
- [接头角色](../../src/zijinhua_tekla/classifiers/plate_joint_roles.py)中，同面双母材背衬、单侧边缘背衬、开放缝根背衬、隔板接头背衬都存在模型焊缝条件。吊耳和部分横向加劲支承也用焊缝筛选；[箱体切片角色](../../src/zijinhua_tekla/classifiers/section_plate_roles.py)还用焊缝改变加劲板间隙门槛或支持隔板归属。以下行为测试实测双母材接头的最终角色，其余条目是静态追踪发现。
- 本分支的[旧测试](../../tests/test_staged_part_roles.py)明确要求部分无焊缝样例返回空。迁移时需逐个检查其几何是否足以定位接头根部和背衬构造。单侧板边贴靠与有独立接头几何的样例应分别验证，不能用移除所有焊缝条件的办法迁移。

### 本轮可复现结果

[自动契约测试](../../tests/test_recognition_contracts.py) 接入标准 unittest 发现流程。折板夹具有两个有限直段，保留原始实体及两个段的候选面，没有上游确认的宽面或厚度方向。背衬夹具提供窄条、两侧母材和朝背衬反侧张开的斜面，通过角色清单实际使用的候选判定函数检查角色与引用面。

| 对照 | 契约期望 | 当前运行 |
|---|---|---|
| 缺宽面事实，保留折板各候选面 | 保留实例，下游不得自行给出局部板厚方向 | 失败。两段均输出了法向 |
| 同一折板的剖口和孔 | 剖口待复核，说明缺少哪类事实；保留已知折板和无孔结论 | 失败。形态和孔结果保留，却给出“无剖口” |
| 两母材与背衬构造齐全，模型焊缝指向两母材 | 识别垫板，并引用两母材、背衬面、斜切面及相关焊缝 ID | 通过 |
| 几何完全相同，删掉焊缝 | 保留角色和上述几何依据，相关焊缝列表为空 | 失败，变为待核 |
| 几何完全相同，把焊缝另一端指向远处实例 | 保留角色和上述几何依据，不将错指焊缝列为接头旁证 | 失败，变为待核 |
| 仅贴在母材内部，模型声明有焊缝 | 保留几何不足，不能确认接头背衬 | 通过 |

PowerShell 在本工作区设 `$env:PYTHONPATH=(Resolve-Path src).Path` 后运行 `python -X utf8 -m unittest discover -s tests -p test_recognition_contracts.py -v`，6 项中 2 项通过、4 项失败。全库发现 439 项，421 项通过、4 项失败、14 项跳过，失败均来自上述新增反例。测试没有跳过或豁免已知违约。

读取冻结几何及方向产物核对了 511 个实例 ID，两个集合相同。另以临时输出目录执行 `python -X utf8 tools/regression/run_frozen_sets.py <输出目录>`，99 件和 511 件两组的状态、角色逐件对照均为零差异，后者主材为 16＋16＋5 件。该脚本使用冻结的方向、候选轴和切片，验证其后的主材台账；本轮没有从 Tekla 重新采集或重跑 564 构件。下一项实现工作是补齐由单件层交付的局部几何，再把消费者迁到同一份事实，复跑时须从变更的生产环节开始。
