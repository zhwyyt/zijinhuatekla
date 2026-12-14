# 桌面端原型交接（2026-12-14）

今天和用户逐条讨论了团队桌面端的交互，并用 HTML 原型确认。所有决定见[设计文档](../design/2026-12-14-desktop-app-design.md)。本文记录原型现状、怎么运行、做过哪些验证，以及明天从哪里接着做。

## 分支与位置

- 分支 `feat/desktop-app`，从 `feat/t3-main-material` 的 `b0fd03c` 拉出。工作树在 `C:\Users\Administrator\.codex\worktrees\desktop-app\zijinhuatekla`。
- 识别工作仍在 `feat/t3-main-material`，工作树在 `...\t3-main-material-trial\zijinhuatekla`，本分支不改那边。
- 主目录 `I:\zijinhuatekla` 检出的是出图分支 `exp/tekla-native-part-drawing`。今天没有切换主目录的分支。原型最早写在主目录被忽略的 `outputs/prototype-planner/`，现在源码已复制到本分支的 `prototypes/desktop-app/`，以本分支为准。

## 原型源码

| 文件 | 生成的页面 | 内容 |
|---|---|---|
| `export.html` | 深化导出原型.html | 获取选中构件、构件类型校对、清单模板、上传 |
| `批次首页原型.html` | 原样复制 | 批次阶段、权限、作废/转交/重新上传、任务单编号 |
| `planner2.html` | 计划复核工作台原型.html | 构件清单、零件复核（三维）、单据预览 |
| `corrections.html` | 改判汇总原型.html | 改判分组、证据、归因、Claude Code 接口示例 |
| `build_prototype.py` | 以上全部 + data2.json | 从识别运行目录读取数据并嵌入页面 |

运行：

```text
python prototypes/desktop-app/build_prototype.py "I:/zijinhuatekla/outputs/benchmark-lug-20261210-run19/benchmark-lug-20261210"
```

- 产物默认写到 `outputs/desktop-app-prototype/`（git 已忽略）。四个页面靠文件名互相链接，要放在同一个目录里。
- 依赖：本仓库 `src`（脚本自己加到路径里）、numpy、shapely、xlrd。脚本还会读用户桌面上的模板 `3.中船1号楼外框4层梁零构件图清单2026.12.08.xls`，从中取示例构件行，只取名称、规格、数量，不取人名。
- 页面之间的状态用浏览器 localStorage 互通，只为原型演示，正式版改由服务器保存。用到的键：`planner-proto-v2`、`export-proto-v1`、`batch-home-proto-v2`、`corrections-proto-v1`。

## 本轮实测

- 在本工作树运行构建脚本：4 个构件、327 件零件、667 个螺栓孔、268 行示例。五个产物和主目录原构建逐字节一致：三个嵌入数据的页面、批次首页、data2.json。
- 每次修改后，都用 `node --check` 检查页面脚本的语法，再用 Playwright（Edge，无头）跑相应流程，全部没有页面错误：
  - 导出页：获取/追加选中构件、批量设类型、同一区域已有有效批次时禁止上传、从首页“重新上传”时预填、上传后首页出现新批次。
  - 批次首页：切换角色后权限正确；作废必须填原因；转交后原计划变为只读；确认要求关键项清零、班组分完；任务单编号首次填写后自动递增（ZH-0099 → ZH-0100）；列表头筛选正常。
  - 计划复核：主材形态“未知”会拦住确认，改成“同截面”后解除；20 件角色待核允许确认。单据预览的 sheet 清单、按厂拆分、拆型材后出现 s/x/f 板、发现场单独成表、下料线构件不出任务单，都核对过。要求完成日期在预览里填写后，回写到批次首页。
  - 改判汇总：工作台里做过的改判能实时出现在这里；归因保存后刷新还在；接口 JSON 带上证据字段和归因说明；两张表都能按列筛选。
  - 各页面在手机宽度下都没有横向滚动。
- 没有运行 Python 单元测试。本分支除新增原型和文档外，没有改动 `src/`。

## 已知限制（原型）

- 单重、总重、面积为空，原因是导出器还没读这些属性（见设计文档第 9 节）。
- 只有 T2-4 层这一个批次接了真实识别数据。批次首页的其他批次是示例数字，示例构件行没有零件。
- 改判汇总里的“示例历史”是用真实零件的证据造的演示数据，页面上有标注。工作台不记录改判时间，本批改判的时间按打开汇总页的时间显示。
- 拆型材只是界面预览，正式拆板以 linggoujian 引擎为准。

## 明天从这里继续

1. 请用户回复设计文档第 10 节的两个问题：构件类型代码要不要拦住确认；型材零件不进任何下料单是不是漏洞。
2. 定后端方案：服务器技术选型、批次和改判的数据存储、接口（先实现第 7 节给 Claude Code 的只读接口），以及怎么调用导出器、识别链、生成器和 linggoujian 拆板。
3. 导出器补读模板所需的 Tekla 属性（`USER_FIELD_4/1`、`WEIGHT_NET/GROSS`、`AREA_NET`、`DRAWING.TITLE`）。
