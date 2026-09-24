# 单张载频干涉分析与计算模块

复杂合成单图与 kimi-k3 在线指标分析的真实窗口演示已录制，桌面两份MP4及数据、数值对照、调用范围见 [录像记录](evidence/video-demo/README.md)。在线API分析实际计算摘要，像素波前重建由传统算法完成。

## 使用

1. 启动`dist/interferometry/AxiRayLab/AxiRayLab.exe`，从顶部新建项目或打开已有项目。
2. 左侧选择“干涉分析”，点击“载入合成示例”，然后点击“计算波前误差”。也可通过“导入条纹图片”选择灰度PNG/TIFF。
3. 查看原图、频谱、选定侧带、包裹相位、解包相位、波前及拟合残差。底部显示PV、RMS、低阶系数和检查建议；波前色标为nm。
4. 结果自动写入当前项目。重新打开项目后，点击“恢复历史结果”，双击作业记录；原图、参数与结果恢复后可重新计算，保留历史结果。
5. “用分析模型解释指标摘要”调用计算模块页选定的在线或本地模型。在线模式只发送本次指标摘要，不发送原始图片。模型失败时保留算法结果和规则建议。

“计算模块”页面管理载频算法、在线API、本地llama.cpp模块的启用与状态，以及分析提供方选择。模型名、地址、凭据继续在“模型与API”自由填写。本地模型未安装时显示缺资源状态；关闭本地模块不影响传统算法。

## 输入与物理定义

输入为64—2048像素宽高的单帧灰度PNG/TIFF，文件≤32MiB。保留原图字节和哈希，支持8/16位及浮点灰度；彩色截图不自动转成强度。ROI输入为`x,y,width,height`，留空表示整图。首版采用ROI中心圆口径，口径占短边比例0.2—0.8，暂不支持任意遮挡掩膜或多连通区域。

载频X/Y单位为cycle/pixel，方向与所选共轭侧带决定相位符号；用户可反转符号。当前手动填写载频、带宽、波长与参考，未实现自动标定或自动侧带搜索。测量波长必填；没有已知波长时不进行nm换算。图中解包相位默认去活塞，波前指标可选择去拟合倾斜；“原重建”指标指去活塞后的值，绝对活塞不可从单张条纹恢复。

算法为Hann窗、傅里叶侧带余弦滤波、载频解调、双向相位解包一致性检查、OPD换算和六项圆口径归一化拟合。采样/带宽限制会影响恢复结果，首版面向连续、平滑、有可分离侧带的条纹。有效口径内低调制度、解包不一致、高梯度、侧带间隔不足等给出错误原因。质量检查不构成对所有混叠/低质量图像的自动判别保证。

## 演示数值与建议

内置图片明确为合成示例，波长632.8nm、载频(0.125,0.0625)、滤波半径0.035、口径比例0.65。独立解析真值为70nm离焦多项式加35nm像散多项式。当前真实计算为PV约156.916nm、RMS约39.216nm；相对真值的像素RMS差约3.723nm，PV指标偏差约16.814nm。该偏差包含有限带宽滤波效应，详见`evidence/interferometry/numerical.json`和预先记录的验收域。

建议由真实指标生成，包括主要低阶像差、参考/焦面/对准核查和复测方向；在线模型可辅助解释。具体材料去除量、垫片厚度与机床指令需要测量几何和工艺响应，当前不输出未知实物的加工量。无实物图片，本轮以合成真值验证，实际仪器待验证。

## 接口与扩展

- 模块配置：`backend.list`、`backend.save`；持久文件`backends.json`独立于密钥，版本冲突拒绝覆盖。
- 干涉：`fringe.import`、`fringe.example`、`fringe.solve`、`fringe.history`、`fringe.view`、`fringe.explain`；GUI和CLI复用Service，计算走独立Compute。
- AgentStart可携带`fringe_request`，经计划审核调用同一`fringe.solve`，不修改光路或生成加工审批。导入与模块配置仅宿主可调用。
- 资源：原图按Base64 JSON存入哈希资源库，数组用原ArtifactRef；项目事件关联输入、作业、参数与结果，无旧数据库迁移。
- 模块注册在`backends.py`，合同在`backend_contracts.py`。传统工具、聊天分析、未来专用计算能力分别声明；首版内置三项受控适配，专用模型或其他计算任务仍需实现对应适配器与验证。不加载任意用户脚本，不承诺任意模型文件可零适配计算，也不静默回退到远程服务。

CLI示例（工程根目录）：

```powershell
.venv/Scripts/python.exe -m axiraylab.cli modules
.venv/Scripts/python.exe -m axiraylab.cli fringe-demo --project D:/AxiRayDemo
.venv/Scripts/python.exe -m axiraylab.cli fringe-history --project D:/AxiRayDemo
```

实际图片使用`fringe --project <已有项目> --request <JSON>`，JSON含`image_path`和`settings`；参数模板见`examples/interferometry/settings.json`，图片见`examples/interferometry/carrier_256.png`。大数组保存在项目，界面返回≤96×96预览，计算使用全分辨率。

## 本轮验收

全量153项通过（245.64s）；最终GUI/干涉专项18项通过（75.09s），122份Schema和ruff通过。Windows实际EXE按钮计算、保存退出、第二进程重开恢复同一结果引用通过；三个EXE共36项源码对应检查通过。证据在docs/evidence/interferometry的regression-final、gui-final、frozen-create、frozen-reopen、bundle.json。

在线服务真实返回GLM-5.3-zjsl，指标解释成功；首次输出上限失败保留在online-explanation.json，成功重试在online-explanation-retry.json。此验证为真实在线调用，Agent编排的自动测试使用明确REPLAY_TEST并执行真实数值工具。本地Qwen、专用计算模型、GPU、实际仪器数据与干净机验证未执行。
