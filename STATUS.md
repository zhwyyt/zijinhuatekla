# STATUS

更新时间：2026-12-09 · 分支 `feat/t3-main-material` · 2026-12-09 之前的逐轮记录见[归档](docs/verification/2026-12-09-status-archive.md)

## 当前阶段

T3 识别链按 [L1–L8 分层契约](docs/design/2026-11-26-recognition-tolerance-and-layer-contracts.md)运行。冻结批次经单件几何、跨件关系、候选主轴、取站切片、主材成员与形态，再到附件、牛腿、承托架和零件角色，最后发布复核页。代码位置见 [README](README.md)，交接关系见[数据流图](docs/design/2026-12-04-recognition-data-flow.md)。旧 bundle 主线（桌面版、`export-excel`）冻结，不再改动。

## 各能力现状

| 能力 | 现状 | 依据 |
|---|---|---|
| L2 单件几何 | 交付宽面、厚度及方向、面内跨度、型材截面、斜切、孔口实测尺寸 | [单件几何](docs/verification/2026-11-30-single-part-geometry.md) · [孔尺寸](docs/verification/2026-11-30-hole-dimensions.md) |
| L3 跨件关系 | 四批 816 构件、15,896 件已回放；面边接触按容差表交付状态 | [四批回放](docs/verification/2026-11-30-full-part-relation-replay.md) · [容差契约](docs/verification/2026-12-01-contact-tolerance.md) |
| L7/L8 主材 | 8 个构件 872 个实例与基线一致；T2-3GKZ-12 识别 11 件主材，三段 7/7/4；T2-5GL-21 沿弧验证 | [连续占位](docs/verification/2026-12-04-continuity-before-section.md) · [圆弧](docs/verification/2026-12-07-curved-path-continuity.md) |
| L4 零件特征 | 9,253 件有实体，435 件检出剖口，620 件待核；14 件变化待业务验收 | [切割事实](docs/verification/2026-11-30-thickness-cut-facts.md) |
| 牛腿 | 511 件重建得 11 组，另 5 条支路待核 | [几何迁移](docs/verification/2026-12-08-geometry-function-audit.md) |
| 承托架 | 两根实梁分别为 1 组 16 道、5 组各 2 道 | [承托架](docs/verification/2026-12-03-support-brackets.md) |
| 零件角色 | 四批 15,896 件中焊接垫板 916 件（186 件未经人工确认），8,242 件待核；156 件人工垫板自动识别 154 件 | [钝边背衬](docs/verification/2026-12-01-backed-cut-land-replay.md) |

## 最近一轮：结构整理（2026-12-09）

只做等价重构，识别结论不变。[整理记录](docs/verification/2026-12-09-structure-cleanup.md)

- 删除 13 个转发模块；读取、摘要和 JSON 写出统一使用 `frozen_io`。吊耳、夹板的几何测量已移入事实层，正式判定链上不再有登记的几何运算。
- 各批跑阶段移入 `src/zijinhua_tekla/t3/`，按层分模块；T3 判定函数在 `t3/judge/`，试验在 `trials/`；`classifiers/` 只剩已冻结的旧主线。`tools/` 只保留命令行，参数不变。
- 修复两处随哈希种子变化的输出顺序；中间 JSON 改为紧凑格式，交付 JSON 保留缩进。
- 验证：全套测试 519 项通过、14 项跳过；归属检查 20 个登记函数、0 条问题。85、147、90 件三个冻结批次用 `tools/regression/replay_chain.py` 全链回放，换哈希种子逐字节一致，按值与改前一致。

## 基准集（2026-12-09）

从徐汇 T1 地块导出 6 个 T2 构件，共 324 件，用户已完成手工标注，正在逐项细调。到第 12 步（2026-12-10），主材状态、外形、孔、剖口均为 324/324，构件截面、形态、轴线、折点、牛腿均为 6/6，零件角色 213/324。对接夹板、发现场连接板、横向内隔板、连接板、焊接垫板全部一致。[运行记录与产物](docs/verification/2026-12-09-benchmark-xuhui-t2.md)

## 风险与注意事项

- 用新代码只重跑旧批次的部分阶段时，会因上游摘要不符被拒绝读取，需从该阶段起重跑。
- 本机 `pip install -e` 仍指向旧出图目录。直接运行脚本时请设置 `PYTHONPATH=src`；`offline.py` 已自行设置。
- 人工复核积压（垫板、隔板、剖口阳性等）见 [TASKLIST](TASKLIST.md)。
- 本工作树的 `outputs/` 已于 12-09 误删，用户确认可以重跑。99 件样本批次需要从 Tekla 重新导出。回归参考清单已还原到 `I:/zijinhuatekla/outputs/regression-references-20261209/`，详见[整理记录](docs/verification/2026-12-09-structure-cleanup.md)。

## 下一步

1. 继续细调基准集零件角色：余下差异为附件 83、加劲板 14、开孔附加板 12、吊耳 2，需逐类确认口径。之后按[阈值清单](docs/verification/2026-12-09-threshold-inventory.md)细调：A 类 12 处按契约改并回放；定下主材并列后的选取顺序；轴线折点、闭合、贴合改为按零件关系推断。
2. 视需要拆分 `l7_l8_material`、`roles`、`attachments` 等大模块的内部结构。
3. 按 TASKLIST 推进人工复核积压。
