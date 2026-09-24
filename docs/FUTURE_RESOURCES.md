# 模型、数据集与GPU预留接口

用户当前没有大模型、数据集或显卡。本文件是后续接入清单；任何条目均不表示已配置或已验证。产品不自动下载，也不使用远程provider替代。

## Qwen本地接口（已实现加载协议，真实推理未测）

Python合同runtime.ModelManifest，导出为schemas/ModelManifest.schema.json。字段：model_id固定Qwen/Qwen3.5-9B；quantization当前Q4_K_M；model_path/model_sha256；template_path/template_sha256；binaries包含path、sha256、backend(CPU/CUDA/VULKAN)、qualified。

文件路径相对清单所在目录，内容必须匹配实际SHA256，不接受占位哈希。模型/模板/引擎来源、revision及许可另附来源记录。独立llama服务绑定回环地址，进程归属、健康与工具调用冒烟分开检查。用户设置仅保存路径；“加载成功”与“硬件探测到”各自有状态。

CPU是保留的回退候选，仍须足够RAM、支持指令集及兼容引擎。当前策略最低可用RAM为12GiB；硬件探测是瞬时值，不能视为模型内存验收。GPU未来先验证具体引擎/驱动/模型组合，再将该二进制qualified标真，不能仅凭显卡名称授权。真实模型使用tools/model_smoke.py，记录任务输出、峰值内存、时延和失败回退；缺资源前不运行或伪造该测试。

## E5 ONNX接口（待实现并验证）

沿用手册§16.5—6的multilingual-e5-small、384维、query/passage前缀、tokenizer与CPU ONNX Runtime路线。当前未提供ONNX加载器/嵌入文件，不把确定性稀疏检索当成混合RAG。

后续工作：锁实际revision/权重/tokenizer/输入图/许可，独立导出环境对照200组中英文与长文本；token预算分块、向量权限过滤、RRF及索引原子切换与性能测试。未通过前保持SPARSE_ONLY。不得从本文生成空向量索引或伪造200组验收。

## 数据集合同（预留，无训练数据和训练管道）

schemas/DatasetManifest.schema.json及DatasetEntity.schema.json定义dataset_id、kind(DESIGN_TASK/PROCESS_EPISODE)、source_asset_ids、entities。实体必须登记entity_id、customer_id、part_id、batch_id、topology_family、time_block、split(TRAIN/DEVELOPMENT/CALIBRATION/TEST)。同一隔离维度的组不能跨split；目前保守采用各维独立隔离。它只校验声明结构，不检查真实记录完整性或数据权利。

将来需增加实际记录schema、已审核SourceAsset关联、原始文件hash和ProcessEpisode实际动作/复测真值检查；没有实际量的记录仅可用于资料检索。现有SourceAsset只开放DOCUMENT/LOCAL_RETRIEVAL，training_allowed恒false。扩展前先给迁移和独立回归证据；不能把文档检索审批当作训练授权。

## 上线与试点尚缺

真实Qwen/CPU/GPU、E5、客户数据和实物工艺资格、干净Windows标准账户离线冷启动、完整DPI矩阵、Qt分发路径专项审查以及客户试点。当前开发包commercial_release=false，后续只有实际证据齐备才能变更资格状态。
