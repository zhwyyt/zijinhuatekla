# Zijinhua Tekla

[T3 分层架构与代码处置](docs/verification/2026-12-07-t3-architecture-disposition.md) · [按函数、阶段、字段查看源码及调用](docs/verification/2026-12-07-t3-function-inventory.html)。主材台账保留相关零件对及方向待核原因。附件与独立牛腿报告列出缺切片或部分待核实例；缺少附件清单时提示从同批输入重建。


Tekla 深化模型的构件角色、构件复杂度与零件特征识别。2026-10-10 起以已人工验收的实验成果为正式基线，10 月正式识别主线为 `feat/recognition-mainline`。

当前 T3 分支 `feat/t3-main-material` 以单件事实文件交付宽面、厚度方向、实测厚度、面内跨度、型材截面和局部斜切证据。方向与特征复核需要使用新版几何。运行方式与两批逐件清单见[单件几何验证](docs/verification/2026-11-30-single-part-geometry.md)。

单件层交付厚度方向的切割事实，加工特征层按面标出全厚度或部分厚度剖口。使用下方复核命令时需提供带新版切割字段的几何文件。见[切割事实验证](docs/verification/2026-11-30-thickness-cut-facts.md)。

成品孔口提供几何实测值，螺栓组提供标称值。旧几何文件应从同批快照重跑。各类孔的尺寸字段及实测范围见[孔尺寸验证](docs/verification/2026-11-30-hole-dimensions.md)。

新批次在单件层保存切片用有限面、实材范围和宽面外环。端板、板段支承、背衬缝根与共面搭接读取同批附件事实。旧数据按单件、关系、切片/主材、附件的依赖顺序重建。`python tools/check_geometry_ownership.py --list` 可查看剩余计算。全链验收使用 `--require-complete`。[迁移范围和角色回放](docs/verification/2026-12-01-geometry-fact-ownership.md)

带三点圆弧的型材可沿实际路径验证主材。复核页显示主材、圆弧与直段的组合以及折点数。沿弧连续证据不足时保留待核。见[实件回放](docs/verification/2026-12-07-curved-path-continuity.md)。

## 梁侧承托架

运行 `recognize-part-roles` 后在输出目录打开 `承托架复核.html`。每组可查看外沿件、横杆和斜撑，或托板和肋板的零件编号、实例 ID 及接触面。对应机器清单为 `承托架.json`。几何模块交付相对主材的方向和接触关系，角色模块据此判定用途和分组。旧文件缺少 `bodySideRelations` 时，请从同批输入重跑 `tools/run_attachment_units.py`。目前自动确认至少两道支撑共用一个外沿件或托板的梁侧构造。[分组实例和适用范围](docs/verification/2026-12-03-support-brackets.md)

## T3 跨件关系

焊接垫板与待核零件可在离线三维页逐件标注。打开[本轮审核页](I:/zijinhuatekla/outputs/backing-web-review-20261201/web/index.html)，或按[数据来源与生成入口](docs/verification/2026-12-01-backing-web-review.md)重新生成。

焊接垫板可追溯到小板背面实际托住的切口，包括斜切到底部之间留有钝边的情况。用现有冻结关系重建附件后，角色 JSON 的 `weldBacking` 可分别查看整件垫板和局部背衬。核对实例及旧数据重跑结果见[钝边背衬验证](docs/verification/2026-12-01-backed-cut-land-replay.md)。

T3 的 `recognize-part-roles` 会从牛腿内部三板关系、箱腔隔板周边附件、纵向 T 肋盖板和双侧缝根解释主要用途。旧附件需要重跑附件入口以取得牛腿板边上下贴合事实。实测与示例见[节点角色回放](docs/verification/2026-12-01-joint-role-rules.md)。

板缝和垫板背衬读取实际面边覆盖。使用旧关系或附件时，请从同批单件事实重建 partRelations.v7 和附件再运行角色识别。人工复核和自动识别分别对账。见[板缝验证](docs/verification/2026-12-01-backing-size-contract.md)。

在 T3 冻结批跑中，先从单件几何生成同构件与跨构件的零件对，再把同一份关系交给主轴、主材及附件角色。输出可查成品面号、覆盖和间隙。Tekla 焊缝留在独立的声明对照表。旧几何需从原批次重跑以带上构件实例 ID 和邻件成品面。

```powershell
python -m zijinhua_tekla.cli part-relations --batch <冻结批次目录> --geometry <实例几何证据.json> --out <接口目录>/relations.json
python tools/run_attachment_units.py <冻结批次目录> <实例几何证据.json> <切片目录> <主材目录> <附件目录> --relations <接口目录>/relations.json
```

完整主材批跑使用 `python tools/batch/offline.py <批次目录> all`。实际读写关系与逐段交付规则见[数据流图](docs/design/2026-12-04-recognition-data-flow.md)。

批跑入口 `tools/batch/offline.py` 的 `interfaces` 阶段生成关系文件，`axes` 阶段读取它。从同批几何重新生成 v6 关系、主轴及附件清单。每条有限面边见证的 contactState 由关系层按容差表交付，原始有符号偏差和覆盖随记录保留。折板和折线型材的接口可追溯到实例、折段及实际支承范围。[折段支承回放](docs/verification/2026-11-30-folded-member-support.md)。主轴与附件共用螺栓定位，角色可读取单侧预装背衬的母材边与覆盖证据。[单侧预装垫板回放](docs/verification/2026-11-30-single-host-backing.md)。四批逐对关系、逐件角色及错指焊缝对照见[四批回放](docs/verification/2026-11-30-full-part-relation-replay.md)。

## 正式识别入口

2026-11-17新增独立OCP几何内核试验：5个平面直边样例及45个剖面对照通过；用户随后要求处理曲线/曲面，现已有3个带来源重建候选及8项专项测试，曲面全域验收仍待完成。尚未接入正式识别或解决原124件形态缺口。见[平面验证](docs/verification/2026-11-17-planar-cad-kernel-trial.md)及[曲面验证](docs/verification/2026-11-17-curved-geometry-trial.md)。

2026-11新增独立R1快照几何试跑入口：`python -m zijinhua_tekla.trials.native_section_trial --batch <R1目录> --assembly-id <实例ID> --output <新JSON路径>`。输出候选轴、逐件真实截面和组合内外环；不生成主材确认标签，不接入下述正式GUI/Excel链。数据范围、0.1 mm与建模间隙的区别、测试及当前未决项见[试跑记录](docs/verification/2026-11-16-t3-native-section-trial.md)。

第①步方向分组当前**未验收**：T3-P-4918局部识别已通过，局部段分组接入草稿已有基础测试；三个选定构件共511件中仍有124件几何未解释，须先补齐当前样本，不能只推进已支持的部分。见[三构件审计](docs/verification/2026-11-17-selected-sample-geometry-audit.md)。单件核验入口：`python tools/run_local_plate_geometry.py --batch <R1目录> --part-id <实例ID> --output <新JSON路径>`；仅输出局部几何事实，不生成主材或工艺结论。此前单件范围见[局部几何验证](docs/verification/2026-11-16-local-plate-geometry-step1.md)。

安装与验证：

```powershell
python -m pip install -e .
python -m unittest discover -s tests
```

Qt6 桌面入口（2026-10-12 用户确认验收通过）：

```powershell
python -m zijinhua_tekla.cli gui
```

单文件程序位于本地 `dist/ZijinhuaTekla/ZijinhuaTekla.exe`，无需单独安装 Python 或 Qt。模块1从已打开的 Tekla 2017 模型导出当前选择集，保存到所选目录下的独立数据集；模块2选择导出目录或 bundle，输入项目名称、工程区域及结果目录后生成 Excel。两模块均在后台运行，显示日志、进度与错误提示。操作前提和构建命令见 [桌面版使用说明](docs/desktop-user-guide.md)，验收记录见 [Qt6 交付验证](docs/verification/2026-10-12-qt6-desktop-acceptance.md)。

批量命令与 GUI 共用同一报告函数：

```powershell
python -m zijinhua_tekla.cli export-excel --root <导出目录> --project-name <项目名称> --project-area <工程区域> --out outputs
```

输入目录包含 `tekla-body-bracket-export.bundle.json` 和 `members/member_<构件号>.json`。输出固定有三张主表：

| 表 | 用途 |
|---|---|
| 构件角色 | 柱、梁、支撑、埋件、楼梯、休息平台等结构职能，以及子类、轴线姿态、规则和证据 |
| 构件复杂度 | 主材截面/形态、轴线形状/折点、牛腿数量/方向/楼层及加工特征统计 |
| 零件特征 | 零件编号、加工尺寸、主材标记、剖口/倒角/切割/洞口/螺栓孔、工序及形状 |

有候选或失败时另带 `连接复核` / `识别失败` 辅助表。近邻不自动升级为焊缝或螺栓连接。零件特征中的既有“构件类型”列指主材截面类型，不替代构件角色。

## 主轴与数据边界

主轴使用已验收的 `AlignedSpanMemberAxis`，实现在 `I:\xingcaisuanfa`；bundle 的 `memberAxisEvidence.source` 和 member 的 `LongitudinalAxisSource` 应为 `assemblyParts.alignedSpanCentroid`。`Member.MainAxis` 是主段，`AxisSegments/GuidePolyline` 保留折线链。Python 不重新按最长零件推轴。

历史 cache 仍可用来诊断，报告和 GUI 会提示旧主轴/来源不一致；这些输出不能充当新主轴的验收结果。编号只用于身份和精准清单核对，不补造结构角色证据。

同号构件可以有多个装配实例；批量识别优先按装配 ID 读取 `members/batch_summary.json` 中的完整快照，不能把最后写入的同号 member 文件用于其它实例。旧数据没有完整快照且实例身份不一致时，进入 `识别失败`，不自动替代。单构件指定 `--assembly-id` 时使用同一装配身份校验。

主材优先消费新主轴下的局部截面证据：BOX 使用闭合空腔及核心壁板身份，H 使用不同站位重复的完整上翼缘、腹板、下翼缘切片，并关联主件。完整证据确认的短分段不受旧绝对长度或整轴占比门槛否决；真实截面冲突保留 UNKNOWN。证据不足的兼容路径仍保留原筛选条件，原生型钢主件不由附属板重新定义。验证范围及待人工确认的新结果见 [局部截面主材验证](docs/verification/2026-10-10-local-section-main-material.md)。

单构件兼容入口仍保留 `emit-excel`、`analyze`、`compare`；真实加工清单只作对照，不反馈修改模型识别标签。默认不生成图纸。

## 工作区与项目路标

分阶段的全批角色识别入口为 `recognize-part-roles`。使用冻结的 R1 快照、逐件几何、主材与附属关系，输出零件角色明细及本批夹板现场发运清单。命令及已验证范围见[全批试跑记录](docs/verification/2026-11-19-t3-assembly-part-roles.md)。

逐件复核可生成一个离线网页。打开后按构件、角色、状态或实例编号查找，选中零件即可旋转、缩放，并看它在整根构件上的位置。以下命令在仓库根目录运行，后续批次替换两个同批次输入文件即可。

```powershell
$env:PYTHONPATH='src'
python -m zijinhua_tekla.cli part-role-review --roles outputs/all-part-roles-20261119/零件角色.json --geometry outputs/instance-geometry-20261118/实例几何证据.json --out outputs/t3-role-review-20261119/零件角色三维复核.html
```

打开网页后点「牛腿复核」可按单元查看同组成员、根部宿主及外部接口。「待核分支」单列尚需确认用途的零件组，两处均可按成员编号查找。

复核梁身或柱身主材可用同批主材清单生成独立网页。默认整组显示，点左侧任一实例即可查看成品外形、孔数及尺寸、基本形态、剖口和依据。可按剖口状态筛选，剖口实体面以玫红色显示，绿色实线描出实体孔口。提供同批 R1 目录后，浅蓝虚线在当前零件表面标出仅由螺栓组确认的孔位，同时可按孔轴对账并核查焊接对侧。

```powershell
python -m zijinhua_tekla.cli main-material-review --batch I:/zijinhuatekla/outputs/recognition-validation-20261114/t3-03 --ledgers outputs/main-material-20261118 --geometry outputs/thickness-cuts-20261130/511/实例几何证据.json --out outputs/t3-main-material-review-20261120/构件主材三维复核.html
node tools/export_part_feature_workbook.mjs outputs/t3-main-material-review-20261120/构件主材三维复核.html outputs/t3-part-feature-review-20261120/T3零件特征清单.xlsx
```

配套的带图 Excel 可用 `node tools/export_role_review_workbook.mjs <复核页.html> <交付表.xlsx>` 从网页生成。生成端需要 Node.js、`playwright`、`@oai/artifact-tool`、`jszip`，以及 Playwright 的 Chromium 或用 `REVIEW_BROWSER` 指定的本机 Edge/Chrome。接收人可直接打开 HTML 或 Excel。

上游主材清单由 `tools/run_section_main_material.py` 读取同批几何、方向、端面关系和构件切片生成。入口默认按 BODY 判定成员。相邻站位的实材占位和板端接续决定拼板主体，整体型材按实例跨站证据识别。成员确定后逐段命名，支持十字形和带翼缘十字。逐件报告和三维复核页同时显示沿轴截面变化、主材形态、轴线形状及折点数量。截面类型待定时仍交付主材清单。

- `src/zijinhua_tekla/`、`tests/`：正式识别代码及回归。T3 链按层分布：
  - `geometry_facts/`：L2 单件、L3 跨件和按站位的几何事实
  - `interpretation/`：只读已交付事实的解释函数
  - `t3/`：各批跑阶段（`l1_source`、`l2_geometry`、`l4_features`、`l6_axes`、`l7_sections`、`l7_assemblies`、`l7_membership`（L7 成员认定）、`l8_form`（L8 截面命名）、`l7_l8_material`（L7/L8 阶段编排）、`attachments`、`roles`、`corbels`、`brackets`、`publish`），以及批次文件名 `layout`
  - `t3/judge/`：主材成员、附件和零件角色的判定函数，其中 `joint_roles` 负责附件板的节点角色
  - `trials/`：独立的几何试验，不在批跑链上

  `tools/` 中的同名脚本只保留命令行，参数不变。`classifiers/`、`pipeline/`、`adapters/`、`geom/` 以及 `reports/` 中的 Excel 与图纸模块属于旧 bundle 主线，已冻结。
- `prototypes/desktop-app/`：团队桌面端的 HTML 原型源码和构建脚本（`feat/desktop-app` 分支），用法见[交接记录](docs/verification/2026-12-14-desktop-app-handoff.md)。
- `docs/design/`：当前设计与验收要求；`docs/verification/`：验证证据与历史记录。
- `cache/`、`outputs/` 及根目录 CAD/Excel：被忽略的本地业务现场，不是版本基线。
- 零件出图单独保留在 `I:\tmp\zijinhuatekla-part-drawing-engine`、`codex/offline-part-drawing-engine`，后续独立开发。

先读 [STATUS.md](STATUS.md)、[TASKLIST.md](TASKLIST.md) 和 [识别主线设计](docs/design/2026-10-10-recognition-mainline.md)。本地 `main` 仍在旧出图历史上，当前识别工作以收尾分支为准；本轮不直接重写或推送 main。
