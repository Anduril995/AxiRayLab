# AxiRayLab v1.0.0

AxiRayLab 是面向固定式卫星激光通信光路的设计优化与装调修配工作台。产品目标是把光学设计、干涉测量、误差分析和人工审核连接到同一项目记录中，逐步形成可复测的加工修正建议。

## v1.0.0 已实现

| 方向 | 当前能力 |
|---|---|
| 单张干涉图 | 导入具有可分离空间载频的灰度 PNG/TIFF，进行傅里叶侧带解调、相位解包、低阶像差拟合，显示 PV/RMS、频谱、相位、波前和残差；结果可保存、重开。 |
| 传统算法库 | 6 项受控算法参与当前计算；另收录 8 项 scikit-image 开源算法源码、许可和来源，标记为待适配。 |
| 光路设计 | 通用光路的几何追迹、波动/耦合计算、约束优化、提案审核和版本保存。 |
| 装调修配 | 示例测量的状态估计、三点支撑/垫片等参考补偿计算、审核和复测记录。 |
| Agent 与模型 | 统一服务接口支持本地 Qwen 配置、在线 Anthropic/OpenAI 兼容 API、受控工具调用及对话历史。模型名称自由填写。 |
| 项目与交付 | SQLite 项目记录、资源校验、备份、保存重开；PyInstaller onedir Windows 便携构建。 |

当前干涉分析给出波前误差与调整方向。将波前误差换算为具体去除量、垫片厚度或镜座修正量，需要对应工件的测量几何、材料、装夹和工艺响应标定。真实实验图适配与这条定量修配链是下一优先级。在线模型分析计算摘要；图像数值由计算模块产生。

## 快速体验

环境为 Windows 10/11 x64、Python 3.12。已有项目隔离环境时：

```powershell
.\tools\run.ps1
```

首次准备开发环境可运行 `./tools/bootstrap.ps1`。它在项目内安装冻结的 Python 与依赖。

演示单张干涉图：

1. 顶部新建单镜项目，左侧进入“传统算法库”，保存默认算法链。
2. 进入“干涉分析”，导入 [复杂合成条纹图](examples/interferometry/compound_fringe_512.png)。其 [参数与来源](examples/interferometry/dataset.json) 包含波长 632.8 nm、载频 (0.125, 0.0625) cycle/pixel、侧带半径 0.035、口径比例 0.65。
3. 点击“计算波前误差”，查看原图、频谱、侧带、相位、波前及残差。默认链在该合成图上得到 PV 约 275.635 nm、RMS 约 58.462 nm。
4. 保存项目，关闭后重新打开，并在历史结果中双击恢复。

“载入合成示例”使用程序内置的另一张图片，其数值不同。在线分析可在“模型与 API”页选在线模式、填写地址/模型/密钥、测试连接，然后在干涉页点击“用分析模型解释指标摘要”。源码仓库不保存 API 密钥；Windows 运行时密钥由当前用户加密保存。跨电脑需重新配置。

## 开发与验证

唯一产品源码位于 `src/axiraylab/`：GUI、CLI、Agent 调用同一 Service，Service 管理项目事实和审批，Compute 处理计算快照；合同使用 Pydantic，项目资产通过受控引用保存。架构见 [ARCHITECTURE](docs/ARCHITECTURE.md)，接口见 [API_CONTRACTS](docs/API_CONTRACTS.md)。

```powershell
.\tools\test.ps1
.\.venv\Scripts\python.exe tools/export_schemas.py --check
```

Windows onedir 构建使用 `./tools/build.ps1`。计算模块为独立进程；PyInstaller 产物和个人数据均不纳入 Git。原型验证包括合成真值对照、算法链兼容、GUI 计算与保存重开、便携包解压后运行。实际验证范围见 [干涉分析](docs/INTERFEROMETRY.md) 与 [算法库](docs/ALGORITHM_LIBRARY.md)。

## 后续路线

1. 真实实验干涉图：背景、噪声、掩膜、载频识别与二维相位解包的适配和数值验证。
2. 建立测量几何与工艺响应标定，将波前误差映射为加工位置、方向、幅度及预计残差。
3. 完善 Agent 的诊断、提案、用户审核和复测流程；扩展相移图组与仪器波前导入。
4. 接入并验证本地 Qwen、专用模型和 GPU 路径，沿用同一计算与证据接口。

## 版本与保密

`v1.0.0` 为首个对外同步的源码基线。后续修订在 `main` 分支提交，稳定版本使用 `vX.Y.Z` 标签，README 和发布记录同步更新。发布仓库设为 **Private**。源码只包含程序、合同、测试、可公开的合成示例及第三方许可；个人配置、密钥、客户数据、开发交接包、原始手册、构建产物和验收日志留在本地。

开源算法归档的来源、许可证与适配状态见 [OPEN_SOURCE_ALGORITHMS](docs/OPEN_SOURCE_ALGORITHMS.md)；第三方告知见 [THIRD_PARTY_NOTICES](docs/THIRD_PARTY_NOTICES.md)。
