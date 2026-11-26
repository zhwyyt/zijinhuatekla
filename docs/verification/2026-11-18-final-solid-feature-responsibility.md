# 最终实体与操作解释职责调整核查

2026-11-18。用户确认最终实体决定形状、建模操作辅助解释特征。本次修改设计和推进队列，没有修改生产识别代码或Tekla模型，没有将511件改标为识别成功。

## 代码检查

- `src/zijinhua_tekla/classifiers/native_section_trial.py::prepare_part`读取finalSolid面、环、法向和顶点，不读取Fitting或其他操作匹配结果。它检查面自身可用性和闭合性；这与操作源平面是否匹配是两件事，现有检查未删除。
- `local_plate_geometry.py`和`local_direction_groups.py`从准备后的几何获得局部形态和方向，未读取Fitting匹配结果。其形态支持范围仍有缺口，本次未绕过这些真实缺口。
- `tools/run_native_model_representation_audit.py`中的SOURCE_FORM_READY/NEEDS_REVIEW仅表示来源盘点状态；当前src、tests及其他tools没有消费nativeRepresentation作为几何放行状态。不得把这些状态等同于最终特征识别成功或失败。
- “先查清10个操作平面偏差才能继续”存在于任务安排，而非上述代码的实际分支，因此本次撤销任务前置要求，不增加一个虚假的代码放行开关。

## 6252离线核验

输入为2026-11-17保存的`live-read-02.json`。将实时读取的17个面按R1字段包装后交给当前工作树的prepare_part；profile/编号等必要元数据保持一致，仅改变操作记录。

| 操作记录条件 | 几何准备结果 | 所有原始顶点和环坐标 |
|---|---|---|
| 无operations字段 | PLANAR_SHELL_READY | 完整保留 |
| operations为UNAVAILABLE | PLANAR_SHELL_READY | 完整保留 |
| 注入与原位置明显不同的Fitting平面 | PLANAR_SHELL_READY | 完整保留 |

三种输入均检查调用前后字典不变、准备点集逐值相同、每个面环逐值相同。面自身最大残差为0.0657944018 mm；B点到操作平面的0.13159 mm不参与该检查。核验产物：`outputs/live-t3-p6252-20261117/final-solid-priority-check-20261118.json`，含输入及实现SHA256。

范围限于现有几何准备函数；不是原导出批次端到端重跑，不证明6252完整板段形态已被现有解释器识别，不证明操作归属或通用圆弧算法已经完成。

## 本次交付与后续

已更新推进策略、曲面设计、局部板段设计、样本审计、STATUS/TASKLIST及决策记录：实际边界、特征解释、来源诊断分开；R40可解释，实际B点保留，操作偏差不作统一阻塞条件。保留0.1 mm/0.01°、BoltGroup孔事实特例及当前511件完整解释要求。

下一步按当前任务队列实现连续圆弧面链关联及原始端点表达，再核PolyBeam实际局部段；不继续以解释Tekla内部求交偏差作为主线任务。
