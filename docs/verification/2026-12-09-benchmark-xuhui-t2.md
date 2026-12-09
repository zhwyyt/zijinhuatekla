# 徐汇 T1 地块 T2 基准集：首轮自动结果

日期：2026-12-09 · 分支 `feat/t3-main-material` · 代码 `c0dd58b` 之后（含复核页渲染修复）

用途：用户在 Tekla 中选了 6 个构件。先跑一遍自动结果，用户手工标注后作为基准集，再对照它细调阈值和规则。本文只记录自动结果和产物位置，不代表正确率。

## 输入与运行

- 模型：`徐汇T1地块.db1`（`G:\tekla模型\徐汇T1地块`）。
- 冻结导出：`I:/zijinhuatekla/outputs/benchmark-20261209/`，包含 `batch/`、`selection/`、`host-types.json`、`member-prefixes.json`。
  - 用 `TeklaRecognitionExporter.exe` 导出，耗时 52 s，退出码 0。
  - 6 个构件、324 个目标零件、18 个上下文零件、139 个螺栓组、385 条焊缝。
  - 一致性检查为 `UNCHANGED_OBSERVED_FIELDS`，错误 0。
- `host-types.json`：两根 GKZ 为柱，四根 GL 为梁。`member-prefixes.json`：前缀 `T2-`，3GKZ 为柱、5GL 为梁。
- 运行：`python tools/regression/replay_chain.py run I:/zijinhuatekla/outputs/benchmark-20261209-run I:/zijinhuatekla/outputs/benchmark-20261209`，依次跑 `offline.py all`、附件、角色与承托架、牛腿，用时约 53 s。单件几何没有报告问题。

## 产物（`I:/zijinhuatekla/outputs/benchmark-20261209-run/benchmark-20261209/`）

| 文件 | 用途 |
|---|---|
| `基准标注表.xlsx` | 手工标注用。"零件"表每个实例一行，"构件"表每个构件一行；黄色列为人工填写 |
| `构件主材与零件特征复核.html` | 主材与零件特征三维复核 |
| `roles/零件角色三维复核.html` | 零件角色三维复核 |
| `构件试跑汇总.json`、`ledgers/`、`roles/零件角色.json`、`features.json` | 机器结果 |

标注表由 `tools/regression/annotation_sheet.py <运行目录>` 生成。

## 自动结果

| 构件 | 类型 | 截面 | 主材 | 主体之外 | 主材待核 | 主材形态 / 轴线 | 零件角色待核 |
|---|---|---|---:|---:|---:|---|---:|
| T2-3GKZ-12 | 柱 | 分段拼板 | 11 | 79 | 0 | 变截面 / 直线 | 70 / 90 |
| T2-3GKZ-4 | 柱 | 箱形 | 4 | 133 | 0 | 同截面 / 未知 | 48 / 137 |
| T2-5GL-21 | 梁 | 整体型材 | 1 | 0 | 39 | 未知 / 圆弧与直段组合 | 39 / 40 |
| T2-5GL-26 | 梁 | H 形 | 4 | 14 | 2 | 变截面 / 未知 | 12 / 20 |
| T2-5GL-6 | 梁 | H 形 | 5 | 23 | 0 | 变截面 / 未知 | 12 / 28 |
| T2-5GL-8 | 梁 | H 形 | 3 | 6 | 0 | 同截面 / 直线 | 1 / 9 |

- 零件特征：324 件中无剖口 303、有剖口 14、待复核 7；外形方块 213、异形 111。
- 零件角色：待核 182；已给角色的有加劲板 62、焊接垫板 34、连接板 12、横向内隔板 6，以及主材各角色 28。
- 牛腿 0 组，承托架 0 组，现场夹板 0 组。

## 本轮发现并修复

`reports/part_role_review.py` 原先把证据中所有名为 `joints` 的字段都当作夹板。`interpretation/joint_lands.lap_joint`（搭接连接板）的 `joints` 是每个宿主的接触列表，因此本批生成复核页时报错。之前的 T3 批次没有出现过搭接连接板，所以没有暴露。现在只渲染带 `boltGroups` 的夹板记录，并新增一条测试。去掉修复时该测试失败，加上后通过。识别结果不变。

## 待人工标注后核对

- 两根柱子都没有识别出牛腿，T2-3GKZ-4 有 137 件。
- T2-5GL-21 沿弧主材与此前一致：1 件主材，其余待核。
- 多数构件的轴线显示"未知"。
