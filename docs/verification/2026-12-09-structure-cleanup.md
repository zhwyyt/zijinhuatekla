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

## 第 2 批：统一读取与摘要（本轮实测）

- T3 正式链中，`json.loads(P.read_bytes())` 统一改为 `frozen_io.read(P)`，`sha256(P.read_bytes()).hexdigest()` 统一改为 `frozen_io.digest(P)`。涉及 7 个 src 模块、4 个 runner 和 2 个批跑脚本。
- 新增 `frozen_io.target_ids(manifest)`，替换 5 处重复的 TARGET 集合写法。
- 保留未改的写法：
  - "先读一次原始字节，再算摘要、再解析"的写法，保证校验的就是实际使用的那份字节。
  - 5 处"按清单核对 connections.json"：各自的报错文案不同，且和其他条件合在一起判断。
  - 所有写出格式（紧凑、默认分隔、缩进 2）：统一格式会改变字节和下游摘要。
  - `tools/batch/check_delivery.py`：保持不依赖本包，可独立运行。
- `geometry_facts` 中三份向量函数语义不同（零向量处理不同，角度有的取绝对值、有的带符号），不合并。
- `audit_instance_geometry.extract` 语法树变了（只改了摘要写法），已更新它在归属清单中的摘要，登记的几何操作不变。

结果：

- 全套测试 519 项通过，14 项跳过。
- 归属检查剩 20 个登记函数，边界问题 0 条。
- 三批回放与基线逐文件一致。

## 第 3 批：流水线代码移入 `zijinhua_tekla.t3`（本轮实测）

函数按原文移动，只改了导入路径；`tools/` 下同名脚本保留原有参数，只做命令行外壳。

| 新模块 | 来源 |
|---|---|
| `t3/l1_source.py` | `tools/run_native_model_representation_audit.py` 全部，以及 `audit_instance_geometry` 的 `unpack`、`extract`、`assembly_context` |
| `t3/l2_geometry.py` | `tools/batch/run_batch.geometry_stage`、`audit_instance_geometry.generate` |
| `t3/l4_features.py` | `tools/batch/publish_review` 的 `collect_features`、`unavailable_parts` |
| `t3/l6_axes.py` | `tools/run_spatial_axis_trial.py` |
| `t3/l7_sections.py` | `tools/run_candidate_sections.py` |
| `t3/l7_assemblies.py` | `tools/run_frozen_main_material.py` |
| `t3/l7_l8_material.py` | `tools/run_section_main_material.py` |
| `t3/attachments.py` | `tools/run_attachment_units.py` |
| `t3/roles.py` | `reports/assembly_part_roles.py` |
| `t3/publish.py` | `tools/batch/publish_current.py`（模块级脚本改为 `publish_current(root)` 函数），以及 `publish_review.publish` |
| `t3/layout.py` | 新建：批次内各阶段共用的文件名 |

几点说明：

- `run_candidate_sections` 和 `run_frozen_main_material` 都有名为 `run` 的函数，因此分成 `l7_sections` 和 `l7_assemblies` 两个模块，不改函数名。
- `geometry_stage` 原先经试验模块 `local_direction_groups` 转发取得 `group_instance_candidates`，现在直接从 `geometry_facts.directions` 导入，是同一个函数。
- `publish_current` 找不到项目前缀配置时，回退到仓库中的 `cases/t3-member-prefixes.json`。代码移进包后改为向上四级定位，仍然指向同一个文件；三个回放批次都走了这条回退路径。（该配置已于同日取消，改为按编号代号查 `cases/member-types.json`，见[基准集记录](2026-12-09-benchmark-xuhui-t2.md)。）
- 测试和回归脚本改为导入包模块，不再从 `tools` 导入，也不再往 `sys.path` 插入 `tools`。`offline.py` 和 `replay_chain.py` 的子进程 PYTHONPATH 只保留 `src`。
- 归属清单里 3 条 `tools/...` 键改为 `src/zijinhua_tekla/t3/l1_source.py#...`，摘要不变。`LEGACY` 中的 `reports/assembly_part_roles.py` 改为 `t3/roles.py`。

结果：每一步都跑了验证。

- 全套测试 519 项通过，14 项跳过。
- 归属检查剩 20 个登记函数，边界问题 0 条。
- 三批回放与基线逐文件一致。
- 8 个命令行外壳的 `--help` 均能正常启动。

## 误删 Codex 工作树 `outputs/`（2026-12-09）

为了用 `a641567` 复跑回归，曾建立一个临时工作树，并用目录联接指向本工作树的 `outputs/`。删除临时工作树时执行了 `git worktree remove --force`，删除顺着联接进入目标目录，把该 `outputs/` 下的 37 个子目录全部删掉了。主目录 `I:\zijinhuatekla\outputs` 不受影响。用户确认可以重跑。

无法重跑恢复的内容：

- 99 件样本的冻结批次 `selected-review-20261123/batch`：需要从 Tekla 重新导出。
- 回归参考清单 `main-material-20261118` 和 `selected-review-20261123/body-membership/*`：已按逐实例的状态与角色还原到 `I:/zijinhuatekla/outputs/regression-references-20261209/`。还原依据是删除前当天的一次回归，它保存了全部实际值，以及与参考不同之处的参考值。

`tools/regression/run_frozen_sets.py` 默认从本工作树的 `outputs/` 读取输入，在补齐输入之前无法直接运行。

## 环境提示

本机 `pip install -e` 指向 `I:\tmp\zijinhuatekla-part-drawing-engine\src`。不设 `PYTHONPATH=src` 直接运行时，导入的是那份旧出图代码。`offline.py` 和 `replay_chain.py` 显式设置了 PYTHONPATH，不受影响。

## 输出顺序固定（用户确认后修复，会改变文件字节）

此前同一份输入每次运行写出的文件字节可能不同，原因有两处，都是遍历集合时顺序随字符串哈希种子变化：

- `t3/l7_l8_material.identify_body` 用成员集合生成每站的 `roles`。台账 JSON 的键顺序和主材报告里的成员排列因此每次不同，附件记录的 `ledgerSha256` 也跟着变。现改为 `dict.fromkeys(sorted(members), ...)`。
- `t3/attachments.source_labels` 遍历 ID 集合生成 `sourceLabels`。下游只按 ID 取值，但键顺序每次不同。现改为按 ID 排序遍历。

本轮实测：

- 修复后分别用 `PYTHONHASHSEED=1` 和 `PYTHONHASHSEED=2` 全链回放三个批次，产物逐字节一致（不含日志）。
- 与修复前的基线按值比较，只有 T2-3GKZ-12 两处不同：附件的 `ledgerSha256`，以及主材报告中 3 行的成员排列。台账按值完全相同，报告按名单排序后也一致。
- 全套测试 519 项通过，14 项跳过；归属检查 0 条问题。
- 新基线为 `refactor-replay-20261209/base-a`，修复前的基线保留为 `base-a-before-order-fix`。
- `replay_chain.py` 默认仍固定种子 0，可用环境变量 `PYTHONHASHSEED` 改变种子。

## 第 6 批：L7/L8 分文件，节点角色规则移入 judge（本轮实测）

- `t3/l7_l8_material.py` 拆成三份：
  - `l7_membership.py`：`identify_body`、`settle_nonmembers`、`attach_relation_issues`
  - `l8_form.py`：`describe_body`
  - 原文件只留阶段编排：`run`、`main`、`write_report`
- `t3/roles.py` 的 `_joint_candidates` 移到 `t3/judge/joint_roles.py`，改名为 `joint_candidates`（原先就被测试跨模块导入）。它和其他判定模块一样，直接调用事实层的测量函数。
- 函数体按原文移动，只调整了导入。测试 `test_section_name_cannot_change_membership` 的替换目标随函数改到 `l8_form`、`l7_membership`。这条测试验证的正是"L8 命名不能改变 L7 成员"。
- 验证：
  - 全套测试 519 项通过，14 项跳过；归属检查 18 个登记函数、0 条问题。
  - 三批回放与上一提交逐字节一致。

## 第 5 批：吊耳、夹板几何迁移与 L7 文字依赖核查（本轮实测）

**吊耳。** `t3/roles.py` 改为调用 `geometry_facts.installed_eye.installed_eye_contours` 测量，输入沿用原口径：附件根部接触、本构件邻件、角色阶段的吊耳模板。判定函数 `judge.lifting_lug` 只读第一个测得的轮廓及其净空是否被挡。
- 事实函数修了两处：
  - 邻件参数原来是生成器，第一个轮廓检查后就耗尽了。现在先转成列表，每个轮廓都按同一批邻件检查。
  - 遇到缺面时保留已测得的轮廓，不再整体清空。
- 删除 L3 中无人读取、也没有测试的 `liftingEyeFacts`，以及 `part-relations` 的 `--lifting-template` 参数。它的接触口径（所有同面接触）与角色层的根部接触不同，且正式批跑从未传入模板。
- 新旧对拍：在 2640 个变体输入上结果一致。变体包括接触顺序与子集、净空挡与不挡、板厚不符、无模板、轮廓变形。旧实现遇缺面会抛异常，新流程按"无吊耳"处理。

**夹板。** 拆成三步：
1. `judge.splice_candidates`：只做按盖板配对等集合逻辑。
2. `geometry_facts.splice_layout`：测量法向一致度、层位、螺栓包含、两端螺栓区段、轴与法向夹角、耳板跨度。
3. `judge.splice_joints`：对测量值使用原有的比较表达式。

集合运算改用 `-`、`&` 运算符，避免归属检查器把 `difference`、`intersection` 误判为几何运算。新旧对拍：2 组随机种子各 4000 个用例，全部一致，其中分别有 249 个和 237 个识别出夹板。

**L7 是否读 L8 角色文字。** 逐处核对 `settle_nonmembers` 和 `identify_body`：L7 只把每站 `roles` 的键当作"站上有哪些主材实例"使用，不读角色名；`settle_nonmembers` 在 L8 命名 `describe_body` 之前执行。12-08 那轮已经去掉了这项依赖，本轮核实后关闭。

**验证：**
- 全套测试 519 项通过，14 项跳过。
- 归属检查剩 18 个登记函数、0 条问题：3 个是 L1 读原始实体，2 个只有测试调用，13 个在 `trials/`。正式判定链上已经没有登记的几何运算。
- 三批回放：吊耳改动后，`relations.json` 只少了 `liftingEyeFacts: {}`、`liftingTemplateSha256: null` 两个空字段，其余按值一致；夹板改动后，与吊耳改动后的结果逐字节一致。

## 第 4 批：分开 T3 判定、试验与旧主线（本轮实测）

- `classifiers/` 中 9 个 T3 判定模块移到 `t3/judge/`：`section_main_material`、`body_membership`、`profile_body_sections`、`attachment_regions`、`profile_corbel_roles`、`plate_joint_roles`、`section_plate_roles`、`splice_plates`、`review_features`。
- 4 个试验模块移到 `trials/`：`native_section_trial`、`direction_groups`、`local_direction_groups`、`local_plate_geometry`。现在 `classifiers/` 只剩旧主线的模块。
- `reports/profile_corbels.py`、`reports/support_brackets.py` 移到 `t3/corbels.py`、`t3/brackets.py`。`reports/` 只剩复核页渲染和旧主线报表。
- `profile_body_sections` 原先经试验模块 `direction_groups` 取得 `_interval_union`，现在直接从 `geometry_facts.directions` 导入，是同一个函数。
- 归属检查器扫描路径和清单键都已改为新路径。"事实层不得反向依赖"的禁止名单加入 `t3` 和 `trials`，保持原规则的本意。
- 验证：
  - 全套测试 519 项通过，14 项跳过；归属检查 20 个登记函数、0 条问题。
  - 各命令行入口的 `--help` 均能正常启动。
  - 三批回放与基线逐文件一致；`native.json` 只差源码摘要，来自上一轮 `l1_source.py` 的改动。

## JSON 写出统一（用户确认后实施，会改变中间文件字节）

T3 链中所有 JSON 写出都改为调用 `frozen_io.write(path, payload, indent=None)`，按用途分两种排版：

- 在各阶段之间传递的中间文件用紧凑格式：几何、关系、候选轴、切片、台账、附件、原生缓存。
- 人会直接打开的交付文件用 `indent=2`：`零件角色.json`、`牛腿识别.json`、`承托架.json`，以及原生摘要 CLI 的报告。

所有写出都带 `allow_nan=False`。附件"缺切片待核"分支原先没有这个设置，但它只写原因和 ID，不会出现 NaN，实际行为不变。

本轮实测：

- 三个批次全链正常跑完，各阶段之间的摘要校验在新格式下全部通过。
- 忽略 `*Sha256` 字段后，所有产物按值与上一基线一致。
- `PYTHONHASHSEED=1` 和 `2` 两次回放逐字节一致。
- 字节有变化的文件：`interfaces/relations.json`、`candidates.json` 由默认分隔改为紧凑格式，147 件批次中两者分别由 889 KB 减到 830 KB、704 KB 减到 654 KB。台账、附件和工作文件只有引用的摘要变化；`native.json` 只有记录源码摘要的字段变化。
- 交付 JSON 与 HTML 字节不变。
- 全套测试 519 项通过，14 项跳过；归属检查 0 条问题。
- `replay_chain.py diff --ignore-digests` 用于这类只改编码的变更。新基线为 `base-a`，改前保留为 `base-b-before-writer`。

本仓库旧数据用新代码只重跑部分阶段时，下游会因为上游摘要不一致而拒绝读取。按提示从对应阶段起重跑即可。

## 待用户决定（会改变输出的问题）

目前没有。零散阈值与契约违背清单尚未整理。
