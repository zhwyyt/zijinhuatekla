# 螺栓高精度实体对照实验（2026-12-15）

## 起因

T2-4 层基准批次（`outputs/benchmark-lug-20261210`，4 个构件、327 件零件）原始导出 182 MB，重放后整个运行目录 583 MB，远大于以前的旧格式导出：`selected-mainline-20261010` 有 1306 个构件，只占 577 MB。

按字段拆开零件文件后，89% 是 `boltGroups[*].solidWithHighAccuracy`，即螺杆、螺母、垫圈的高精度网格。单个螺栓组约 1408 个面、3456 条边。每个相关零件各存一份，152 个螺栓组一共存了 213 份。

这个字段来自导出器 `recognition-exporter.r1.1` 编译进去的零件图读取核心 `native-reader.r2b.11`，即 `tools/tekla2017_native_reader/Program.cs` 里的 `bolt.GetSolid(true)`。零件图曾用螺栓实体穿透来证明槽孔。识别链的 Python 源码里没有任何地方按这个字段名读取它。

## 方法

1. 复制冻结输入（`batch`、`selection`、`host-types.json`），删掉 `parts/*.json` 里全部 213 份 `solidWithHighAccuracy`，并重算 `batch/manifest.json` 里每个文件的 sha256 和字节数。其余字段不变。
2. 用 `feat/t3-main-material` 的 `b0fd03c`，执行 `tools/regression/replay_chain.py run`，对原数据和删减数据各重放一遍完整识别链：offline all、附件、角色与承托架、牛腿。
3. 用 `replay_chain.py diff --ignore-digests` 逐文件比对；剩下有差异的输出文件，再逐字段比对。

产物在被忽略的 `outputs/bolt-solid-ab-20261215/` 下：`strip-src` 是删减后的输入，`base` 和 `strip` 是两次重放的结果，`diff-*.txt` 是比对输出。

## 结果

- 两次重放各阶段都正常退出（退出码 0）。
- 不忽略文件摘要时有 126 个文件不同；忽略摘要后，338 个输出文件中有 331 个完全一致。剩下的不同只有两类：
  - `batch/` 下的输入文件：差别就是删掉的那个字段。
  - `work/0–3/geo.json` 和 `geometry/实例几何证据.json`：逐字段比对，每个文件 78 处差异，全部是原样带过来的 `boltGroupRecords[*].solidWithHighAccuracy` 不见了，没有任何其他差异。
- 零件角色、附件、牛腿、承托架、关系、台账等识别结果完全一致。

| | 原数据 | 删减后 |
|---|---|---|
| 原始导出 `batch` | 182 MB | 34 MB |
| 原始导出 gzip | 14 MB | 2.9 MB |
| 整个运行目录 | 583 MB | 72 MB |
| 其中 `work` / `geometry` | 308 / 83 MB | 16 / 10 MB |
| 重放耗时（两边同时跑，仅作参考） | 82 s | 48 s |

## 结论

当前识别链用不到螺栓高精度实体。删掉后识别结果完全不变，原始导出缩小到约 1/5，运行目录缩小到约 1/8。

按删减后的数据粗估（每个构件原始导出约 8.5 MB，gzip 后约 0.7 MB，运行目录约 18 MB），一个 700 构件的批次原始导出约 6 GB，上传压缩包约 500 MB，运行目录约 13 GB。这只是线性外推，各构件的零件数差别很大，仍要用真实大批次实测。

## 后续

- 导出器和零件图读取器编译的是同一份源码（`build.ps1` 引用了 `..\tekla2017_native_reader\Program.cs`）。因此要给识别导出器加选项，跳过螺栓高精度实体，不能直接从共用核心里删掉，否则会影响零件图。改完后用新导出器重导同一批，再按本实验的方法回归一次。
- 本轮没有改代码，没有连接 Tekla，也没有跑单元测试。
