# T3 结构整理（等价重构）验证记录

日期：2026-12-09 · 分支 `feat/t3-main-material`

范围：按已确认的 L1–L8 契约整理代码位置、去重和删除转发层，不改变任何识别结果。旧 bundle 主线冻结不动。会改变输出的问题只登记在文末，由用户决定。

## 验收方法

`tools/regression/replay_chain.py run <输出目录> <批次...>` 复制冻结批次的原始输入（`batch/`、`selection/`、`host-types.json`），用当前代码依次跑：

1. `tools/batch/offline.py all`
2. 把 `evidence/<构件>/slice.json.gz` 解压到 `sections/`
3. `run_attachment_units.py`
4. 有 `host-types.json` 时再跑 `recognize-part-roles` 和 `recognize-corbels`

`replay_chain.py diff <基线> <新结果>` 逐个文件比较：JSON 按值比较，日志跳过，各自根目录路径统一替换。只忽略记录源码文件摘要的 `*implementationSha256` 字段。

使用的批次如下。基线是 `a641567` 的代码，产物在 `I:/zijinhuatekla/outputs/refactor-replay-20261209/base-a`。

| 批次 | 件数 | 覆盖 |
|---|---:|---|
| `selected-main-corbel-20261203-3299566` | 85 | 梁主材、附件、角色、承托架、牛腿 |
| `selected-main-corbel-20261203-6284417288` | 147 | 梁主材、附件、角色、承托架、牛腿 |
| `selected-cross-box-20261204-1796352633698` | 90 | 混合柱十字转箱，L7/L8 分段命名、附件 |

基线确定性：同一份代码跑两次，在 `PYTHONHASHSEED=0` 下 433 个产物文件逐一一致。未固定种子时，T2-3GKZ-12 的主材工作报告行内顺序和台账字节会变化，见文末。

## 第 1 批：删除转发层（本轮实测）

- 删除 `classifiers/` 下 12 个只做 re-export 的兼容文件，以及 `interpretation/hole_labels.py`。所有引用改为直接指向 `geometry_facts/`、`interpretation/` 或 `contracts/`。
- `attachment_regions`、`splice_plates`、`local_plate_geometry` 原先从试验模块 `native_section_trial` 取 `basis`，现改为直接从 `geometry_facts.sections` 取。
- 正式消费链不再依赖试验模块，归属检查器也就不再扫描 `native_section_trial`。同步删除它在 `cases/t3-geometry-ownership.json` 中的 2 条登记，并移出检查器 `LEGACY` 里已删除的 3 个路径。

结果：

- 全套测试 519 项通过，14 项跳过。
- 归属检查剩 20 个登记函数，边界问题 0 条。
- 三批回放与基线逐文件一致。`native.json` 只有导出脚本的源码摘要不同，因为该脚本的导入行改了。

## 待用户决定（会改变输出的问题）

1. **输出顺序不确定。** 混合柱的主材工作报告（`work/*/membership/*.md`）按集合迭代顺序列出成员。台账 JSON 的键顺序也随字符串哈希种子变化，导致附件中 `ledgerSha256` 每次运行都不同。识别结论不变。修复方法是写出前排序，但会改变现有文件字节和摘要。
