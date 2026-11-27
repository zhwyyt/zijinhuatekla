# 改容差前的基线

2026-11-27。对应[识别链收口设计](../design/2026-11-26-recognition-tolerance-and-layer-contracts.md)第 4 节第 1 步的准备工作：改任何门槛之前，先用当前代码存一份单测、整批和冻结回归集的结果。代码版本为 `91fd0aa`，`src` 与 `tools` 无未提交改动。

## 单测

`PYTHONPATH=src python -m unittest discover -s tests`：430 个测试通过，跳过 14 个。日志为 `outputs/tolerance-baseline/unittest-before.log`。

## 564 构件整批

原批次 `outputs/selected-review-20261125-next` 不能直接作基线。它的方向、分组和候选轴是 11-25 17:15 用改过的 `instance_directions.py` 临时重算的；564 份台账里 562 份生成于 16:37–16:42，之后 `profile_body_sections.py`、`run_frozen_main_material.py`、`body_membership.py`、`run_section_main_material.py` 又有改动。产物是新旧代码混合的结果。

因此只复制四样输入（`batch/` 9605、`selection/manifest.json`、`native-cache/` 9258、`weld-context/weld-context.json`），用 `tools/batch/` 按 `geom → interfaces → axes → body → publish` 重跑到 `outputs/tolerance-baseline/batch-before/`。各阶段返回码均为 0，时间记在该目录的 `run-timeline.txt`，代码版本记在 `code-head.txt`。

| 阶段 | 与原批次的比较 |
|---|---|
| geom | 几何 9253 件一致，几何问题清单逐条一致。特征 9258 件、5 条问题，一次通过；原批次首次失败的“连接表摘要不符”系新旧产物混用所致 |
| interfaces | `summary.json`、`welds.json` 逐字节相同，焊缝 7946 条 |
| axes | 方向 9251 件、分组和候选 558 个构件，按键对齐后内容一致。差异只在写出顺序（原批次把 T3-4GL-34 追加在末尾）、JSON 格式和分组引用的方向文件摘要 |
| body | 564 份台账。188 份只有 `reason` 文案变化（723 件），状态和角色不变。T3-4MQMJ-69、T3-4MQMJ-70 由“主体待核”改为单板成立，各 1 件主材、1 件主体之外，来自 11-25 下午 `body_membership.py` 的改动 |
| publish | 564 个构件、9258 个零件。汇总只有上述 4 个构件不同。浏览器检查通过：主材筛选 972 件，剖口筛选 431 件 |

原批次的 `构件主材与零件特征复核.xlsx` 由 Codex 表格工具另行导出，仓库里没有能重现它的脚本，本次基线不含 xlsx。

## 冻结回归集

新增 `tools/regression/run_frozen_sets.py`。它用冻结台账记录的批次号和摘要锁定输入，调用 `tools/run_section_main_material.py` 重跑，按每件的 `(state, role)` 对比。结果在 `outputs/tolerance-baseline/regression-before/`，全部 PASS。

| 回归集 | 输入批次 | 对照 | 差异 |
|---|---|---|---|
| 3GL-241（H）和两个 2YPGL-5（BOX），共 99 件 | 11-23，`6852a110` | `selected-review-20261123/body-membership/ledgers` | 0 |
| T3-5GKZ-10、T3-5GKZ-2（BOX）和 T3-6GL-199（H），共 511 件，其中主材 37 件 | 11-18，`799a507e` | 11-23 `regression/` 台账，以及 11-18 验收的 `main-material-20261118` | 0 |
| T3-4GL-34、T3-P-2939 | 564 构件批次 | 上面的 `batch-before/` | — |

T3-4GL-34 为 H，5 件主材、12 件主体之外；T3-P-2939 出现在 T3-4GL-34、T3-4GL-37、T3-4GL-38 的台账中。

## 待处理

- “方向资料不完整”等文案中的零件号顺序在两次运行间不同（65 件，加上 T3-4GKL-10 汇总），疑为直接遍历字符串集合。不影响判定，但同输入会生成不同文件。本次不改代码。
