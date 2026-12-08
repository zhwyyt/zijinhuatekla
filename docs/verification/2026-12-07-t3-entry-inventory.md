# T3 几何识别入口与产物初盘

日期：2026-12-07  
分支：`feat/t3-main-material`  
HEAD：`0bdee09b6adcb3ebfb7e65b9a5a9cb51393891f2`  
调查依据：当前工作树静态代码追踪，并与 [2026-11-25 T3 批跑入口审计](2026-11-25-recognition-batch-entry-audit.md)中的实际选择、采集和 6,028 件回放记录交叉核对。工作树开始调查前已有大量未提交改动，本记录对应当时可见的工作树整体状态，不代表 HEAD 单独代码。

## 入口清单

| 类别 | 入口 | 当前确认的职责与边界 |
|---|---|---|
| Tekla 选择与冻结采集 | 已验证的独立 `TeklaRecognitionExporter.exe`，使用选择检查、实体证据导出和焊缝上下文补采入口 | 读取当前选择，检查模型/构件身份，输出冻结批次中的 manifest、装配、连接、目标件及上下文件 JSON。2026-11-25 实跑记录覆盖 6,028 目标件、439 上下文件、6,414 焊缝和 2,454 螺栓组。采集源码位于同仓主目录工作树 tools/tekla2017_recognition_exporter；本次按既有实跑审计追踪交接，不把它列为未知流程。 |
| 正式离线编排 | `python tools/batch/offline.py <批次目录> all` | 依次运行几何/特征、关系、方向候选、主材和发布。输入批次目录已存在，此入口不负责采集或创建 Tekla 冻结批次。也可只执行单阶段。 |
| 单件几何与方向 | `tools/batch/run_batch.py <批次目录> geometry` | 校验冻结清单与选择清单，读取原生缓存或重新计算单件事实，生成局部几何、方向、方向分组和几何问题文件。 |
| 零件特征 | `tools/batch/publish_review.py <批次目录> features` | 从几何文件生成零件特征文件，并写入几何文件 SHA。它由 `offline.py` 的 `geom` 分支紧接着调用，实际不属于 `run_batch.py geometry` 的内部执行。 |
| 跨件关系 | CLI `part-relations` | 读取冻结批次和同批几何，输出关系 JSON；由 `offline.py interfaces` 调用，也可独立运行。 |
| 主轴候选 | `tools/run_spatial_axis_trial.py` | 读取关系、方向、分组和几何产物，输出候选轴文件；由 `offline.py axes` 调用，也可单独重跑。 |
| 主材及切片 | `tools/run_frozen_main_material.py` | 按候选分组处理构件，调用切片和主体判定，输出逐构件台账、审计及切片证据；批跑以五个 offset 并行执行。 |
| 发布 | `tools/batch/publish_current.py <批次目录>` | 校验当前几何、特征、候选、主材台账及切片引用，再生成汇总和三维复核页。 |
| 附件单元 | `tools/run_attachment_units.py` | 独立读取批次、几何、切片、主材台账及可选关系文件，逐构件生成附件 JSON 和 Markdown。未列入 `offline.py all` 阶段序列。 |
| 综合零件角色及承托架 | CLI `recognize-part-roles` | 读取批次、几何、切片、主材台账、附件及宿主配置，先写出零件角色 JSON，再由承托架入口重新读取该文件并生成承托架 JSON/HTML。 |
| 独立承托架 | `src/zijinhua_tekla/reports/support_brackets.py` 脚本入口 | 读取几何、附件、角色 JSON 和宿主类型配置，独立生成承托架 JSON/HTML；正式角色 CLI 同样传入刚写出的角色 JSON 路径。 |
| 独立牛腿 | CLI `recognize-corbels` | 读取几何、附件、宿主类型配置和可选切片，独立生成牛腿 JSON/Markdown。未列入 `offline.py all` 阶段序列。 |
| 主材审核 | CLI `main-material-review` | 根据台账与几何生成主材三维复核页，可选读取冻结批次中的螺栓/栓钉信息。 |
| 角色审核 | CLI `part-role-review` | 根据角色 JSON 与几何生成离线三维复核页。 |
| 候选切片试跑 | `tools/run_candidate_sections.py` | 按候选生成逐构件切片文件。正式冻结主材入口内部调用相应逻辑；该脚本也可独立执行。 |
| 主材算法试跑 | `tools/run_section_main_material.py` | 根据几何、方向、候选及切片生成主材/形状台账，可独立运行，也被冻结主材入口和回归脚本调用。 |
| 冻结回归 | `tools/regression/run_frozen_sets.py` | 将冻结输入贯穿几何事实、关系、候选、切片及主材并与参考台账比较；属于回归工具，不是面向批次用户的交付入口。 |

## 正式离线阶段与文件流

`offline.py all` 的当前控制顺序如下：

1. `geom` 调用 `run_batch.py geometry`，写入 `geometry/实例几何证据.json`、`directions/方向候选与实际跨度.json`、`groups/构件方向分组.json`、`names.json` 和 `geometry-issues.json`；随后 `publish_review.py features` 写入 `features.json` 及 `feature-issues.json`。
2. `interfaces` 调用 CLI `part-relations`，写入 `interfaces/relations.json`。
3. `axes` 调用 `run_spatial_axis_trial.py`，读取上述几何、方向、分组和关系，写入 `candidates.json`。
4. `body` 将同一批次分为五个 offset 并行调用 `run_frozen_main_material.py`，写入 `ledgers/`、`audit/` 及构件切片/轴线证据目录。
5. `publish` 调用 `publish_current.py`，校验并写入 `构件试跑汇总.json` 和 `构件主材与零件特征复核.html`。

```mermaid
flowchart LR
    F[冻结批次目录] --> G[run_batch geometry]
    G --> GE[实例几何证据]
    G --> DI[方向候选与实际跨度]
    G --> GR[构件方向分组]
    G --> NM[names 与 geometry issues]
    GE --> FE[publish_review features]
    FE --> FX[零件特征]
    F --> RL[part-relations]
    GE --> RL
    RL --> REL[relations]
    GE --> AX[spatial axis trial]
    DI --> AX
    GR --> AX
    REL --> AX
    AX --> CA[candidates]
    GE --> BD[frozen main material]
    DI --> BD
    CA --> BD
    REL --> BD
    F --> BD
    BD --> LE[主材台账与审计]
    BD --> SL[切片和轴线证据]
    GE --> PUB[publish current]
    FX --> PUB
    CA --> PUB
    LE --> PUB
    SL --> PUB
    PUB --> PR[主材/特征汇总与审核页]
    F --> AU[attachment units]
    GE --> AU
    REL --> AU
    LE --> AU
    SL --> AU
    AU --> AT[附件单元]
    GE --> RO[recognize part roles]
    AT --> RO
    LE --> RO
    SL --> RO
    F --> RO
    RO --> RJ[零件角色]
    RO --> SB[承托架结果与审核页]
    GE --> CO[recognize corbels]
    AT --> CO
    SL -.可选.-> CO
    CO --> CJ[牛腿结果]
```

图中阶段文件是正式主流程的可见交接；附件、角色、承托架及牛腿形成并行的后续支路，不在 `offline.py all` 内。L1 采集入口已经由历史实跑审计确认，其源码在同仓主目录工作树 tools/tekla2017_recognition_exporter。

## 第一轮确认的问题

- `offline.py` 的阶段名 `geom` 同时包住 L2 几何、方向/分组和 L4 零件特征两个阶段入口；仅按阶段名读日志会漏掉 `features.json` 的生成。
- `offline.py all` 当前不包含附件、角色、牛腿和承托架。它们需要使用已有阶段文件另行运行，因此完整 T3 交付不是单个 `all` 命令的产物。
- `recognize-part-roles` 在同一 CLI 调用中先写出角色 JSON，再让承托架入口读取它；分开运行角色和承托架入口时，角色 JSON 成为文件交接点。
- `recognize-corbels` 是另一条独立入口，输入是附件产物，未由上述角色 CLI 自动触发。
- 当前仓库的离线识别从已冻结批次开始；L1 Tekla 选择和冻结采集已由 11 月 25 日批跑审计实证。需要纳入总契约的是导出文件与识别 manifest 的字段/摘要交接，不需要等待采集器源码进入本仓库。

`tools/batch/run_batch.py` 要求冻结的 `batch/manifest.json`、`assemblies.json`、`connections.json` 及 `selection/manifest.json` 已存在；`tools/batch/cache_native.py` 只读取目标件 JSON 并生成可按源 SHA 命中的 `native-cache`。L1 的上游实跑已知，识别侧需继续核对导出字段、身份和摘要如何进入这四个冻结文件及几何事实。

以上为入口初盘，不等于字段契约或失败传播审计完成。下一步沿每个入口读取和写入的 JSON 逐项补生产者、消费者、身份键及摘要校验。
