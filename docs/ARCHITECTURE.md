# AxiRayLab 基础架构检查点

## ALG-01 传统算法库

algorithm_contracts定义可选pipeline及执行证据；assets/algorithms.json提供固定目录，algorithm_library校验清单并管理项目配置事件；compute/algorithm_steps负责可替换预处理/解包，既有compute/fringe保留解调/拟合与质量检查。GUI列表经algorithm.*保存选择，fringe.solve显式提交不可变pipeline，Service核对返回链并持久化。默认链保持前版数值，旧项目无需迁移；扩展方式见ALGORITHM_LIBRARY.md与ADR-043。

## MOD-01 / IFG-01 已实现

backend_contracts为严格Pydantic合同，backends提供受控Registry与原子配置。Service的backend.*管理身份和启用状态，fringe.*通过fringe_service处理输入/结果，compute.fringe在独立进程执行数值；GUI/CLI/Agent共用同一路由。新增作业结果和图像资源使用原项目事件与ArtifactRef，无数据库迁移。进度采用单调编号文件，避免Windows读取锁与替换冲突。

三项内置模块分别为fft-carrier、qwen-local、online-api；聊天模型声明analysis.chat，传统算法声明fringe.solve，不能将聊天模块选为波前计算器。专用模型后续需适配与验证。API与资源约定见INTERFEROMETRY.md；后文规划保留背景。

## 待开发架构增量：MOD-01 → IFG-01

统一模块注册和任务能力分派放在现有Service边界内；GUI/CLI/Agent → Service → Compute或本地/在线模型适配器。传统算法、分析模型、专用计算模型按能力提供不同接口，通过模块清单统一管理。仅合同兼容且验证通过的实现可替换同一数值任务，解释文本与计算证据分离。

MOD-01先复用现有配置与运行进程，增加最小注册/探测/选择/追踪；IFG-01随后以传统算法实现图片分析。本地Qwen暂缺资源，保留接入和缺资源行为，未来无需迁移传统计算。设计与验收见[COMPUTE_BACKENDS_PLAN.md](COMPUTE_BACKENDS_PLAN.md)。本节为计划，未声明实现完成。

API-01：GUI(gui_model)/CLI → Service → OnlineModel（Anthropic/OpenAI HTTPS）或ModelLauncher（本地llama.cpp）。宿主配置/聊天接口不加入Agent权限。DPAPI密钥与online.json独立于项目快照；新增提供方兼容旧设置和项目，无数据库迁移。聊天不自动附加项目；结构化动作沿用原Agent计划和Service审批。详见ONLINE_API.md。

chat_history.py提供用户级JSONL会话存储，Service独占会话写入。会话元信息、成对消息、原子替换及expected_turn冲突检测支持关闭重开；发送预算内上下文与保存完整历史分离，不触碰项目SQLite。

P6产品集成增量：GUI(gui_integration)/CLI/只读Ask → Service → Knowledge（有界项目内FTS5）及Evidence（只读格式化/历史/能力）。所有资料事实仍由Service写入原资源库和事件表；数值继续由独立Compute负责。用户明确暂无模型、数据集、GPU，保留配置/合同，相关能力不自动启用。

当前P4新增路径：GUI/CLI/Agent → Service `design.optimize` → 独立Compute → `compute/design.py` → 同一SystemEngine/Optiland/Prysm。输入和结果由design_contracts约束；变量映射、相关场景、SLSQP、预算、候选和更密终验集中于Compute。Service保存证据并沿用原审批事务，不改变v1/v2快照或数据库表。`design.checkpoint`读取保存候选，`design.resume`在相同快照上重新启动并重新终验。阶段边界参PHASE4.md；下文早期未实现清单为历史记录。

状态：阶段B已获确认并实现基础切片；实际文件映射和范围见下文。依据手册§3—8、17—20、26及新增提示词。

P3增量：optical_contracts.py管理独立v2中性光路与结果合同；adapters/system_optics.py管理Optiland多面追迹/坐标变换，adapters/wave.py管理Prysm标量传播，compute/system.py管理作业数组暂存。Service复用同一作业/审批/持久化流程，不建立第二套项目工程。旧v1参考切片继续保留。兼容与边界详见API_CONTRACTS的P3段和PHASE3.md。

## 唯一工程与依赖

根目录统一建立 `src/axiraylab/`；参考交接包只读。规划模块：

| 模块 | 职责及依赖边界 |
|---|---|
| domain、contracts | SI/Frame/Quantity/对象与状态、Pydantic协议；无Qt/LLM/供应商对象 |
| service | CommandRouter→SchemaValidator→PermissionGate→RevisionGate→JobDispatcher；项目、提案、审批、资源与任务唯一业务写入者 |
| persistence | SQLite仓储/迁移、规范化JSON、资源库、备份；仅Service调用写接口 |
| compute | 快照驱动的确定性数值任务；不写项目基线，不访问业务DB |
| adapters/optics | OpticalEngine接口及Optiland/Prysm适配；第三方对象只在内部存活 |
| agent | LangGraph节点、工具注册、预算；只调用Service命令，无单独算法或DB写入 |
| runtime | HardwareProbe、RuntimePolicy、ModelLauncher、健康检查、Qwen客户端；独立于光学后端 |
| transport | NDJSON编码/限长/关联、进程启动与所有权；不含业务数据库逻辑 |
| gui、cli | 相同Service客户端；GUI事件驱动展示，CLI可驱动相同真实链路 |

GUI(AxiRayLab.exe) → Service(AxiRayService.exe) → 单任务Compute(AxiRayCompute.exe)与llama-server。Ingest和商业引擎进程按能力启用；基础切片仅受限自有JSON输入，不提前造通用导入平台。Optiland几何为首个第三方接入目标；独立解析内核用于对照，Prysm后续按波动能力接入。Optiland确切API/版本须阶段B实查；失败须报告阻断，不能把解析内核包装成已完成Optiland集成。

## 契约与通信

Pydantic v2为生产契约源；Schema生成统一增加Draft 2020-12声明，做结构漂移检查。对象分层：Quantity/Frame/ArtifactRef/Diagnostic/MetricResult/Capability → OpticalSystem和不可变OpticalModelSnapshot → Project/Measurement/Job/Proposal/Approval/AgentAction。沿用工具名；MetricResult承载手册Metric语义，需明确序列化迁移。

遵循AGENTS单位/坐标；snapshot包含所有依赖哈希。frame树必须无环、刚体旋转合法、pivot显式。数组little-endian float64、C-order，波场complex128；ArtifactRef包含内容哈希、dtype、shape、unit、frame、axis_order、mask和生产来源。哈希覆盖规范元数据及数据字节，读取复验；路径限制在授权项目根，拒绝穿越和reparse跳出。

GUI↔Service↔Compute使用UTF-8 NDJSON/LF，protocol_version=1.0，单消息≤1MiB。保留request_id、expected_revision、job_id、event_seq。ACCEPTED仅表示受理；计算完成与质量判定分开。stdout专用协议、stderr日志；父进程并发排空两管道，防堵塞。每2秒心跳；先协作取消，5秒后终止拥有的工作进程。超时/崩溃进入明确终态，旧结果可留作历史证据但不能覆盖当前项目。进程以argv/shell=False启动，Windows Job Object限定清理本应用所有权。

## 数据源、保存与恢复

业务SQLite是事实源；LangGraph checkpoints是编排状态；不可变对象库是数值/原始资源源；UI及聊天为投影。业务模式与权限模式独立字段。一个会话一个Service、一个Agent主写任务，昂贵计算排队；同项目跨会话写锁，避免两个Service并写。

沿用§18.1 `.olm/`工作目录兼容布局：project.json、domain.sqlite、checkpoints.sqlite、objects/sha256、imports、exports、cache、backups。品牌变更不自动改格式扩展名。默认用户区改为LOCALAPPDATA/AxiRayLab；显式portable.flag且可写才用userdata。

资源先同卷临时写入/flush/关闭/哈希/原子rename，再DB事务登记。提交在一个事务中核对expected_revision及批准依赖，插入快照、前移版本、失效批准并记录事件。对象孤儿只记录，自动清理仅无引用缓存；原始资料不自动删除。SQLite WAL/foreign_keys/busy_timeout；数据库仅本地受支持文件系统可写。另存用SQLite backup一致性复制与全部可达资源闭包，不能只复制运行中的主DB。

重开验证格式版本、引用、资源哈希、事件/版本一致性；未知新版本只读或拒绝写，损坏保留原文件。迁移前备份，按显式版本函数迁移。启动将遗留运行Job标INTERRUPTED，按业务账本恢复；不得自动重复提交。保存草稿与提交新基线分离，关闭前显示未提交候选。

## 状态与权限

- TaskRun沿用§7.2：CREATED→REQUIREMENTS_DRAFT→NEEDS_INPUT/PLAN_REVIEW→READY→RUNNING→NEEDS_MEASUREMENT/PROPOSAL_REVIEW/COMPLETED，及PAUSED_USER/PAUSED_BUDGET/FAILED/CANCELLED；审批后可COMMITTED。切片不走实物VERIFIED或制造导出分支。
- Job沿用§17.2：QUEUED→RUNNING→SUCCEEDED/FAILED/CANCELLED/TIMED_OUT/INTERRUPTED。
- Proposal建议DRAFT→VALIDATING→REVIEW_READY/INVALID→APPROVED/REJECTED→COMMITTED，源依赖改变转STALE；Approval独立保存有效期、真实操作者及ACTIVE/STALE/REVOKED/CONSUMED。最终命名在合同工作包固化，所有非法迁移后端拒绝。
- Ask只读现有上下文/结果；Plan只形成计划；Execute仅运行用户已确认计划的允许工具。风险R0—R3沿用注册规格，R2提交必须有真实Approval，基础切片关闭制造工单导出R3。
- 审批绑定base_revision、proposal、测量、坐标标定、光学引擎、模型权重、工艺包、质量策略哈希。手动/回放运行以明确provider身份及无模型状态入依赖，禁止伪造权重hash。
- LangGraph interrupt用于人工审核；副作用经业务幂等账本。键含tool/version/input/policy/request_id，缓存键另定义且不含request_id。每任务模型/工具次数、总时长和重试上限持久化；最多4次模型候选加载，预算耗尽暂停。

## 最小纵向切片（已确认并实现参考夹具）

保留原G04/G05三自由度黄金正负例；新增一个明确标REFERENCE_EXAMPLE的集成夹具，不能把M2支撑例直接挂到M1。

建议mount原点位于参考光学交点(0,0,0.1)m、mount轴与world轴对齐、mirror法向在该架内为(-1,0,1)/√2；支撑点沿用A/B/C，属于虚拟参考安装几何，无真实镜座资格。唯一估计未知量为world-Y微倾beta，其余初始自由度由夹具明确固定。支撑产生的dz/rx/ry全部通过刚体变换作用到镜面，再作完整向量求交；不得复用只接收beta的旧函数隐藏活塞变化。

| 步骤 | 输入 → 输出 | 阶段B可执行验收目标 |
|---|---|---|
| 1 打开 | 自有参考JSON → 中性快照/树/交点 | G01—G05及往返，拒绝坏单位/frame/ID |
| 2 编辑计算 | 允许beta由0到10µrad → 基线/候选结果 | 固定几何G09得到-0.2tan(2beta)、-2beta；UI/CLI一致；不同输入结果改变 |
| 3 反演 | 明确标记的解析合成观测及协方差 → beta、残差、秩 | 12µrad反演误差≤1e-12rad（沿用原测试）；扩展未知量导致秩亏时NEEDS_MEASUREMENT |
| 4 支撑提案 | beta、显式允许轴向下降/上下界 → r及诊断 | r非负且有上限；轴向保持0不可行负例独立保留；solver_success/feasible分列 |
| 5 前向复核 | r→完整候选pose→真实追迹 | 角度及探测残差均报告；不保证活塞后的光斑精确回零；无已确认阈值时INCONCLUSIVE，禁止自行放宽规则 |
| 6 审核提交 | diff/证据/审批/expected_revision → 新版本 | 未批准、过期依赖、重复请求及越权均测试；只提交参考工程候选，不能签发实物工单 |
| 7 保存重开 | 快照/数组/审批事件 → 相同可追溯状态 | 中文空格路径、哈希、取消/崩溃/迟到结果/恢复/另存一致性 |
| 8 Agent/发行 | 相同Service工具链与本地provider → 桌面开发包 | 每步仅暴露3—5工具；回放醒目标注；真实模型单独测；exe同链路并截图 |

补偿选择可按固定倾角目标和rx=0约束最小总去除，允许dz下降范围须用户确认；如果要求光斑与出射角同时严格回零，本夹具单向去除可能无可行解，正确返回失败，不增加动作自由度。具体夹具、数值容差及独立推导见REFERENCE_FIXTURE.md；组合已由tests/test_optical.py验证。完整客户质量阈值保持未定义。

## 模型与发行边界

runtime分记录“探测到设备→候选合格→加载成功→冒烟通过”；硬件候选不等于实测。Qwen3.5-9B/Q4_K_M、CUDA优先、验证后的Vulkan、CPU保底；不得换远程模型或降光学精度。llama只绑定127.0.0.1、随机会话令牌及持有进程身份检查，核验模型/模板/二进制哈希。缺模型保持手动计算，ReplayProvider只供测试并标记。

尽早建单spec共享onedir，Windows原生构建GUI/Service/Compute；Qt插件及科学DLL按实际依赖收集，推理后端DLL隔离。脚本基于自身路径解析，不要求激活环境/管理员权限。阶段B锁Python3.12和实际Windows组合，登记许可；缺模型开发包写明能力。源码测试、exe测试、干净机、真实GPU/CPU推理分列，不能互相替代。

## 当前实现映射与边界

紧凑实现采用contracts.py、persistence.py、service.py、transport.py、client.py、runtime.py、agent.py、gui.py、cli.py与compute/adapters子包，没有为每个概念建立空目录。源码及实际协议见API_CONTRACTS.md。StateGraph使用AsyncSqliteSaver，模型动作只在逐节点允许集合内接受，默认QWEN_LOCAL。测试回放需显式启用。

P2已加入用户区/portable.flag，P3已加入中性文件导入/Frame树及Prysm有限波动，P4已加入有限Design。当前未实现跨请求计算缓存、历史生产版本迁移与完整商业工单；没有生产历史库可迁移，未知版本明确拒绝写。真实模型与发行更新资格仍须独立验证。

## P5 测量与工艺边界

新增measurement_contracts/process_contracts，Compute下measurement/process/compensate分别负责观测估计、过程模型和受限动作。GUI/CLI/Agent仍调用统一Service；数值不进入UI。Service核验原始测量字节与预览hash，持久化不可变ArtifactRef和事件；无需修改数据库表或v1/v2快照结构。

测量绑定快照、探测器局部坐标、物理基准、标定和完整相关协方差。估计保留未知量角色、仅测量SVD/nullspace及不可辨识方差null。补偿作用于估计状态；预固定候选、固定终态预测、用户报告实际量、复测证据分开保存。候选沿用原审批提交事务；新增测量/实际动作事件进入审批依赖，过期提案不能提交。实际动作后必须重测，不把预测当实测。

固定/三点/库存/TIF均为有限参考域，work_order_allowed恒为false。TIF使用独立OSQP计算且尚未回灌完整光路，故无可提交提案。原compensation.solve保留单镜行为，新compensate.solve用于v2。详细能力和未测边界见PHASE5.md。

## P6 资料与恢复

资料先预览→hash确认隔离→显式权利复核→只读检索。Scope绑定项目ID，无跨项目全局资料索引。许可原文、例外说明、复核人和时间保留不可变资源/事件；索引仅含当前批准用途资产，文档不得改变Schema/规则/网络/动作授权。旧项目无SourceAsset事件时行为保持。项目备份使用已有SQLite一致性备份和资源复制，重开核验后才返回verified；源库与已有目标不覆盖。

依赖未新增；FTS5使用Python捆绑SQLite，无外部数据库服务。有限稀疏文本检索不依赖模型；E5 ONNX/向量RRF、训练集导入与真实Qwen/GPU均按能力页和FUTURE_RESOURCES说明保留待配置/待验证。开发包NOT_RELEASED与商业资格分开；不能用软件测试替代客户工艺和干净机验证。

## UI 显示模块

gui.py 保留工作台入口和 Service 调用，gui_theme.py 统一 Fusion/QSS/字体，gui_workbench.py 组织菜单、导航与可伸缩面板。原页面索引与自动切页兼容，展示层不写业务库、不引入数值算法；本轮无主题依赖或工程拆分。视觉与 Qt 操作证据见 UI_REFRESH.md。

ALG-02：目录扩展至14项（6项可用、8项源码储备）。AlgorithmSpec新增带默认值的status/source_url/license字段；旧目录兼容。AlgorithmPipeline、数值实现、项目存储及执行权限不变。详情见OPEN_SOURCE_ALGORITHMS.md。
