# P5 合成参考模板

这些文件均为 REFERENCE_EXAMPLE，不代表客户实测或工艺资格。

在 GUI 的 Compensate / 实测页新建修配参考，使用“参考量测”“估计模板”“补偿模板”可自动绑定当前快照及已保存资源。也可执行 CLI compensate-demo 完成显式参考验收。

- p5_measurement_template.json：将 snapshot_id 改为当前修配参考快照的真实 ID，预览单位/标定/完整协方差，确认文件 SHA-256 后导入；原始字节保留。
- p5_estimate_template.json：measurement_ref 的全零哈希为无效占位符，必须替换为导入返回的真实 ref。
- p5_compensate_template.json：estimate_ref 必须替换为估计返回的真实 result_ref；不得填测量引用或任意文件哈希。
- p5_bond_template.json：合成多输出固定模型，训练和测试实体分离；可在新建修配参考上运行 process.fit_bond。
- p5_tif_template.json：AP1 未镀膜松散参考面，离散响应 m/s，解析驻留为 (2,3) s；仅 process.solve_tif 参考计算，未回灌光路，不生成提案或工单。

工艺请求可复制到 GUI 请求框并选择对应操作。保存重开后资源仍可读取。实际动作只接受用户报告，未知动作量保留 null；之后必须导入新量测才能重估。复测必须使用同一物理基准和条件；跨次噪声相关性缺失时只显示差值，不输出置信区间。
