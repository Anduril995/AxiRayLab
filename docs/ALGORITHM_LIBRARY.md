# 传统算法库 · ALG-01

## 使用

左侧“传统算法库”按处理顺序列出算法。每阶段选择一个，点选行查看适用条件、输入输出、参数和版本。选好后点击“保存并应用到当前项目”，再进入“干涉分析”导入图片、填写波长/载频/口径并计算。也可从干涉页面点击“选择传统算法…”进入。

| 阶段 | 可选算法 | 参数位置 |
|---|---|---|
| 预处理 | 保留原始强度 / 高斯平滑 | 算法库：sigma 0.1—1.0像素 |
| 载频解调 | 傅里叶载频解调 | 干涉页：载频、带宽、符号 |
| 相位恢复 | X→Y / Y→X双向校验解包 | 算法库：选择顺序 |
| 波前分析 | 六项低阶像差与PV/RMS | 干涉页：波长、口径、去倾斜 |

当前六个目录条目组成四阶段链；原始强度与高斯互斥，两种解包顺序互斥，解调和分析为必选阶段。选择原始强度即关闭平滑；计算模块页仍可停用整个载频模块。高斯平滑可能改变调制度和细节，按原质量判据验证，不能保证每幅图都改善。

结果摘要显示实际算法链和版本，结果资源保存每步参数。项目偏好保存独立revision，冲突时重新读取。历史结果恢复原图、数值参数及实际算法配置，可以复算；要把该配置作为项目偏好，回到算法库保存。未保存的列表编辑不改变当前计算。旧历史没有算法字段时按原默认链显示，不回写历史文件。

## 接口与扩展

目录文件为 `src/axiraylab/assets/algorithms.json`，计算实现为 `compute/algorithm_steps.py` 与现有 `compute/fringe.py`。清单内容包括id、version、label、stage、description、input、output、parameters、implementation；implementation用于定位受控代码，不能填任意文件后执行。

新增算法时，在相应计算模块实现纯数值函数，注册受控步骤，扩展选择合同及清单，并添加解析真值、异常与持久化测试。按阶段输入输出兼容性接入现有Service/Compute，不在GUI另写计算。当前选择合同封闭列举可用ID，未知ID或超范围参数在提交时拒绝。

- `algorithm.list`：无需项目，返回目录，Agent可读。
- `algorithm.get`：读取当前项目已保存pipeline及revision，Agent可读。
- `algorithm.save`：用户保存pipeline，要求expected_revision，Agent不可写。
- `fringe.solve`：settings.pipeline显式指定计算链，默认值保持原行为；CLI/Agent同样使用此字段。项目偏好由调用方读取后显式提交，不隐式覆盖API请求。

旧请求可省略pipeline。新计算输出algorithms，Service对照请求校验版本和参数；不改变SI单位、数组合同、波前定义、质量阈值、工具审核或数据库结构。新结果建议由本版或更新版本打开。

## 验证范围

数值测试覆盖两种预处理×两种解包顺序，以及原强度资源保留；解析真值域的像素RMS误差<12nm、PV差<30nm沿用前版标准。专项记录、默认链与前版冻结模块对照、全量结果及发行闭环位于 `docs/evidence/algorithm-library/`，最终状态见HANDOFF与CHANGELOG。实物图适配与定量修配为后续阶段，本阶段未调用在线模型。

ALG-02：目录扩展至14项（6项可用、8项源码储备）。AlgorithmSpec新增带默认值的status/source_url/license字段；旧目录兼容。AlgorithmPipeline、数值实现、项目存储及执行权限不变。详情见OPEN_SOURCE_ALGORITHMS.md。
