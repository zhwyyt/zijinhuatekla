# T3 几何测量迁移

日期：2026-12-08

## 改动

- L2 单件几何输出 `faceAreaFacts`，按最终面编号记录净面积和测量状态。多环按奇偶区域相减，孔洞从面面积中扣除。
- 截面条板的中心、方向和尺寸测量由 L7/L8 分类文件迁到共用几何事实模块，原 `strip` 入口保留为兼容委托。
- 角钢截面的六边形拓扑和腿长/厚度测量迁到同一事实模块，L8 仍负责沿连续主材命名。
- 牛腿拼板截面识别按 L3 接触见证中的两个面号读取 L2 面积，不再在角色层投影面环。
- 型钢牛腿附件改读 L2 `localGeometry.facePlanes` 和 `materialVertices`，不再直接展开 `finalFaces`。
- 型钢附件的坐标基、外伸量、腹板侧和宿主接触面测量迁到 `geometry_facts.profile_attachments`；连接板/加劲板的既有角色条件保留在 `plate_role`。
- 型钢外伸分支的轴线方向、端点投影、端部外伸距离、根部面法向对齐及接触锚点由 L2/L3 字段生成 `profileBranchMeasurements`。附件层保留原 30 度方向门槛、根部来源优先级、0.9 面对齐门槛和外端半径比较，只组合已发布测量值。
- 旧几何快照缺少相应面积事实时，牛腿截面保持待核，并写明需要重建单件几何。
- 型钢附件旧快照缺局部几何时，实例清单和 Markdown 报告保留待核原因。

## 验证

- 面净面积单测覆盖带孔区域和单面测量失败的局部状态。
- 牛腿回归覆盖原七组型钢附件、拼板 H 截面，以及缺少面积/局部几何事实时待核并提示重建。
- 七组冻结分支的 14 块板逐件核对外伸量、腹板面号和翼缘面号，和迁移前结果一致。
- 七组冻结分支逐件核对方向、长度和端点，结果与迁移前一致。缺少轴线、端点或局部面法向事实时输出待核原因，不回读 `finalFaces` 补算。
- 全量测试：511 项通过，14 项跳过。
- 几何归属检查：38 项仍登记，0 条边界问题。
- 本轮未运行正式批次冻结回放；当前验证使用牛腿冻结夹具。

## 范围

本次迁移有限面净面积、截面条板基本测量、角钢截面尺寸及型钢牛腿板件相对宿主的位置测量。牛腿角色判定留在消费层；截面跨度、型钢分支、拼板 H 组、吊耳和夹板测量仍待逐项迁移，不依据函数登记数量整体搬迁或删除。

## 后续：型钢外伸分支测量

- `geometry_facts.profile_attachments.profile_branch_position_facts` 现在从 L2 `straightBeamAxialExtremeVertices`、`native.pathStart/pathEnd`、`localGeometry.facePlanes`，以及 L3 根部界面、接触和型材端部见证生成轴线夹角、面法向对齐、端点轴向位置、主轴径向位置和接触锚点投影。
- `attachment_regions.profile_branch` 不读取 `finalFaces` 或原始接触点，只按原 30 度方向门槛、0.9 根部面法向门槛、端面/有限面/接触锚点优先级和外端径向比较解释测量值。附件产物保存 `profileBranchMeasurements`。必要 L2 字段缺失时该型材进入待核。
- 七个冻结分支逐件核对方向、投影长度、根部端点、外端点和根部宿主，与迁移前记录一致。相关测试 56 项通过；主材入口集成测试因本机临时目录权限/执行时间异常未计入本项验证。
- 几何归属检查由 38 项降至 37 项，边界问题 0。未运行正式批次重算。

## 后续：L7 型材端面接续测量

- `geometry_facts.profile_junctions.end_face_contact` 接收已发布的最终面环和前向轴，统一计算对向端面有限区域交集。
- `full_face=False` 保留 L7 连续候选原有的正面积局部接触口径；`full_face=True` 保留余件归属所需的完整端面覆盖口径。两者没有用接触面积比例互相替代。
- L7 与主材余件入口只消费该测量结果，原接续门槛和材料归属条件不变。
- `test_profile_body_sections` 14 项、`test_section_main_material` 15 项通过，覆盖局部接触、完整覆盖和既有连续/换板案例。
- 中间换板测量同时迁至 `geometry_facts.profile_junctions.bridging_land`，只生成连接实例及两侧面号；L7 继续检查成员数量、跨站空站和接续冲突。
- 既有 `test_mixed_body_through_opposite_faces_of_one_transverse_plate` 覆盖换板双方的朝向和面号门槛。
- 全量回归 516 项通过、14 项跳过；几何归属检查 33 个仍含测量的函数、0 条边界问题；`git diff --check` 通过。
- 未重跑正式冻结构件批次，批次级结果不在本次验证范围内。
- 箱体内腔测量迁至 `geometry_facts.sections.cavity_facts`，测试核对 400 mm² 的基准腔体面积和中心覆盖。该项完成后的全量结果见本轮最终回归记录。
- 组合纵肋的双方板法向、成员轴向跨度、厚度及接触面重叠面积迁至 `geometry_facts.compound_ribs.compound_rib_measurements`。角色层的既有前置条件与三个阈值保持不变，13 项专项测试通过。
