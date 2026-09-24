# 基础接口 1.0

## ALG-01新增接口

algorithm.list返回受控算法清单；algorithm.get返回当前项目pipeline及独立revision；algorithm.save接收AlgorithmUpdate(expected_revision,pipeline)，用户可写、Agent只读前两项。FringeSettings.pipeline默认identity/unwrap-xy/sigma0.5，FringeResult.algorithms保存实际阶段顺序、版本与参数，Service核对计算请求。旧请求可省略字段，旧结果原样读取，无数据库迁移。当前导出126份Schema，扩展合同见ALGORITHM_LIBRARY.md。

## MOD-01 / IFG-01 新增服务接口

`backend.list`返回模块与版本化配置，`backend.save`校验expected_revision、能力及启用状态。宿主可配置，Agent仅可读。`fringe.import(path)`/`fringe.example`返回image_ref；`fringe.solve(image_ref, settings)`要求项目expected_revision，返回标准job_id。`fringe.history`返回已保存结果引用；`fringe.view(result_ref)`返回严格数值摘要及≤96×96显示预览；`fringe.explain(result_ref)`仅宿主显式请求发送指标摘要至选定模型，保存解释事件。

Agent Execute且计划已确认时可调用fringe.solve；只读可查历史和结果，不允许Agent导入任意路径或改提供方。AgentStart新增可选fringe_request，与Design/标量反演请求互斥。122份Schema由tools/export_schemas.py生成；旧请求保持兼容。详见INTERFEROMETRY.md。

## API-01 在线模型增量

| 命令 | 参数 | 行为 |
|---|---|---|
| online.get | Empty | 宿主，返回配置与key_saved，不返回密钥 |
| online.save | OnlineUpdate | 宿主，expected_revision乐观锁、DPAPI加密、原子保存；未完成Agent任务时拒绝 |
| online.test | Empty | 宿主，对已保存在线配置发送简单测试消息 |
| agent.chat | ChatRequest(provider,messages) | 宿主，无需项目；只发送user/assistant历史，固定system提示，不自动附加资料 |
| chat.list | Empty | 宿主，最近100个会话摘要、无法读取数量及存放目录 |
| chat.open | ChatSessionID | 宿主，读取本地会话与消息，不调用模型 |
| chat.send | ChatSend(session_id?,expected_turn,provider,text) | 宿主，Service读取预算内历史→模型回复→JSONL原子保存；不要求打开项目 |

AgentStart.provider兼容扩展ONLINE_API。在线任务记录model_identity并在每次工具调用核对；返回动作仍经过原Schema及固定计划匹配。Ask在模型可用时真实生成回答，仅发送问题；本地缺模型时沿用历史只读检索。下文P6的“Ask未调用模型”只描述此前行为。新Schema见online.py，无旧数据库或settings.json迁移。

当前增量为P6；下文按阶段保留兼容接口。新增资料/证据接口见本页P6节。v1/v2快照、原数值和审批事务保持不变。

P4新增design_contracts为Design请求/结果单一源，保持本页原v1/v2接口兼容。AgentStart仅增加可选design_request；未传时沿用P3分析/单镜补偿行为。

| 工具 | 参数 | 权限与输出 |
|---|---|---|
| design.optimize | DesignOptimizationRequest；expected_revision必须当前 | 宿主或已确认Execute计划；异步Job，结果DESIGN_RESULT及可能为空的proposal_id |
| design.checkpoint | job_id | 宿主；最近完整搜索检查点，当前无评估则明确返回MISSING |
| design.resume | job_id；expected_revision必须当前 | 宿主；原作业停止、base_snapshot仍有效才以检查点初值启动新一轮预算和终验 |

DesignOptimizationRequest包含base_snapshot、variables（含尺度/边界/初值）、requirements、soft_objectives、全部channel_ids、sampling_policy、analyses、scenario_set、validation_scenarios、max_evaluations/time_limit_s、seed/validation_seed及approved_starts。模型不能自行创建真实审批。变量白名单和有限域见PHASE4.md；任意表达式/eval、四元数独立变量、源/基准修改均拒绝。

DesignResult返回termination、evaluations、elapsed_s、同终验设置before、至多3个candidates、best_infeasible、history、candidate_values、diff、qualification和uncovered。feasible为有限光学参考规则结论，独立于求解器success；未通过更密/全部场景复核时无可审核提案。每条规则给出value/limit/guard/signed_margin/unit/assessment。审核与提交沿用proposal.approve/project.commit_patch，不增加数据库版本。

生产源为src/axiraylab/contracts.py，工具动作层在Service中二次按SCHEMAS验证。生成文件位于schemas；`python tools/export_schemas.py --check`验证漂移。Python内部使用不可变tuple与冻结Pydantic对象；JSON数组入站用model_validate_json保留严格语义。

NDJSON为UTF-8/LF，含schema_version=1.0、protocol_version=1.0、request_id、message_type=REQUEST、method、expected_revision和params。行长含LF不超过1MiB；stdout只发协议。普通响应status=OK/ERROR；计算受理返回job_id/status=ACCEPTED，随后JOB_HEARTBEAT/JOB_FINISHED事件带event_seq。SUCCEEDED只代表计算结束；指标独立origin/assessment。异常错误保留E_前缀或真实异常说明；可依错误族处理，不解析自然语言作授权。

| 方法 | 参数模型 | 风险/行为 |
|---|---|---|
| project.create/open/save_as | ProjectPath | 宿主用户文件选择，创建/打开/一致性另存 |
| project.get_context/save/close | Empty | 上下文、校验已持久化内容、释放写锁 |
| model.propose_patch | EditParameters(beta_rad) | R1，仅白名单beta；产生候选，原版本不变 |
| optics.trace | Empty | R1，真实Optiland平面追迹 |
| compensation.solve | SolveParameters | R1，参考量测可选、轴向许可及去除上限；真实反演/支撑/前向复核 |
| proposal.compare/validate | ProposalID | R0读取diff/R1重新追迹候选 |
| proposal.approve | ProposalID | 仅宿主用户；记录当前OS用户名、提案/依赖hash、1小时有效期 |
| project.commit_patch | CommitParameters | R2，必须真实Approval及expected_revision；事务化幂等提交 |
| artifact.get | ArtifactParameters | 仅已登记JSON资源；数组不随协议展开 |
| job.get/cancel | JobID | 读取作业/取消，取消证据保留 |
| agent.start/resume/status | agent.py中的版本化模型 | 宿主任务入口；Ask/Plan/Execute独立；两次LangGraph interrupt |
| runtime.status/import | Empty/ProjectPath | 真实探测及异步导入本地manifest，默认无模型 |
| service.shutdown | Empty | 停止并回收本应用子进程 |

业务工具版本当前随应用0.1.0及契约1.0冻结。日常只读查询不需expected_revision；提案、计算、审核及提交均需当前版本。Agent只能调用AGENT_READ/AGENT_EXECUTE集合且Execute须确认计划，不能调用proposal.approve、文件选择或模型导入。未实现工具返回E_TOOL_UNKNOWN；制造工单不在能力表内。

幂等：request_id与完整规范请求hash绑定。提案、审批、计算受理和提交记录requests表；相同ID不同输入拒绝。提交事务同时写requests与snapshot/approval/proposal/event。LangGraph run_id:step作为工具请求ID，checkpoint重放不会重复提交。尚未启用跨请求计算缓存。

数据单位：m/rad，Frame为T_world_from_local，四元数wxyz，独立局部pivot；support_pose固定[dz_m,rx_rad,ry_rad]。Frame层当前只允许WORLD父节点；完整装配树接口后续版本扩展。Snapshot目前是限定M1平面夹具的严格模型，不宣称支持完整任意OpticalSystem；不支持的几何/未知量应显式拒绝。

MetricResult同时保存origin/assessment，当前参考指标没有正式质量阈值，保持INCONCLUSIVE。估计噪声为输入标准差（默认参考1e-7m、1e-6rad），不代表客户测量能力。补偿几何容差沿用原支撑测试1e-10m/1e-8rad；只审核参考版本，不导出实物工单。

CompensationResult包含estimated_snapshot：它与原基线有不同稳定ID，保存从参考量测反演的状态；candidate在该估计上施加支撑增量，before保持原基线追迹。该字段可选以兼容本轮早期证据。当前只接受REFERENCE_EXAMPLE量测及匹配的源snapshot_id，客户实测接入尚未开放。

ArtifactRef用SHA-256寻址。JSON为规范化排序UTF-8；数组对象为规范元数据行+NPY，明确little-endian float64/complex128、shape、unit、frame和axis_order；hash覆盖整个载荷。基础切片拒绝非有限数组，尚无通用mask导入能力。只允许项目资源库内解析，禁止pickle。

SQLite user_version=1，业务表为project/artifacts/snapshots/proposals/approvals/jobs/requests/events/tasks；checkpoint单独数据库。当前仅支持新建v1及重开v1，其他版本返回E_MIGRATION_REQUIRED并保留原库。没有历史生产版本可迁移，不应伪造升级成功。备份使用SQLite backup API，另存复制全部不可变历史闭包。

## P2用户设置（宿主接口）

`settings.get(Empty)`返回`{paths, settings, notice}`；paths包含root/source/warning/settings_file/runtime_directory，source为EXPLICIT、PORTABLE或LOCALAPPDATA。`settings.save(SettingsUpdate)`接受expected_revision、project_directory、model_manifest，后两项为绝对路径或null；保存前检查目录/文件存在。返回同一结构，revision递增。无需打开项目，设置不进入项目快照或审批依赖。

UserSettings含schema_version=1、revision、project_directory、model_manifest；无自动模型启动或回放模式字段。两项均为用户偏好，重开时路径可能已失效，实际项目打开/模型加载仍由原服务验证。保存只验证路径，模型文件的哈希和资格仍由runtime.import验证。

写入使用单独OS锁与配置revision，冲突返回E_SETTINGS_CONFLICT或E_SETTINGS_BUSY；异常重试前重新读取，设置不使用项目requests账本。E_SETTINGS_INVALID保留损坏/未知版本文件，E_SETTINGS_PATH表示所选路径不存在，E_DATA_PATH表示无有效数据根，E_SETTINGS_SIZE表示超出64KiB。settings命令不加入Agent白名单。新增Schema为兼容扩展，既有35份Schema不变。

## P3通用光路v2

独立OpticalSystem(schema_version=2.0)包含frames/surfaces/elements/assemblies/channels/sources/detectors/materials；各ID全局唯一，WORLD为保留根。SystemFrame父节点可递归，四元数与局部枢轴沿用v1规则。面归属于唯一Element，通道共享原surface_id；装配、镜座及面必须沿父子树关联。面介质链必须连续，反向通道通过Interaction.reverse_media显式交换介质，波长必须位于Material声明区间。常折射率和标量传输率均为显式输入，未自动读取材料/镀膜库。

Surface支持PLANE/SPHERE/CONIC/EVEN_ASPHERE/完整GRID_SAG及圆形孔径；偶次系数从a4开始，向Optiland的a2槽补零，单位依次m^-3、m^-5…。GRID_SAG为完整网格三次样条，拒绝缺测和外推。错误图外部引用不开放。最多64帧、32面、8通道、16材料；输入JSON上限512KiB。

| 宿主/工具命令 | 参数 | 结果与门禁 |
|---|---|---|
| project.create_system | SystemCreate(path,name) | 新建v2参考项目，不覆盖旧目录 |
| system.import | SystemImport(path) | 校验中性JSON并保存原始语义资源，返回SystemProposal；需当前revision，审核后提交 |
| system.frame_patch | FramePatch | 绕显式局部pivot右乘旋转及局部平移，返回提案；不直接写快照 |
| system.export | Empty | 返回当前OpticalSystem，GUI可保存为JSON |
| system.trace/evaluate | SystemAnalysis | 通道ID、16—128方形采样、1—4填充、固定输出视场/Fresnel距离/目标模式；返回现有Job |

system.trace/evaluate加入Agent Execute且已确认计划的白名单；导入/坐标修改不向Agent开放。通用Agent仅完成计划审核后的trace/evaluate，不修改快照、不生成P5实物补偿。旧optics.trace对v2选首通道，compensation.solve对v2明确拒绝。v1原链保留。

Compute返回严格SystemWorkerResult，摘要为SystemTraceOutput及可选WaveSummary。Service验证snapshot/channel、数组名称/单位/shape/dtype/frame/哈希，拒绝缺少数组与越界路径，再写ArtifactRef；作业结束清理该作业暂存目录。典型数组：WORLD中的ray_positions_m/ray_directions；OPL(m)、逐射线功率(W)、有效mask；输出瞳场sqrt(W)/m、OPD(m)、有效mask；远场为sqrt(W)/rad、轴theta_y/theta_x，按dtheta²积分等于功率；received_field对应声明的Fresnel接收平面。NDJSON中只有固定数量预览与引用，不包含全分辨率波场。

输出功率含采样窗损失与孔径/显式透射率，不能把存活射线归一后当绝对透过率。波动从固定平面上的几何eikonal重建出瞳后执行标量传播；不包含逐光学面间衍射、全Jones链或客户离轴天线资格。只去公共活塞，保留倾斜；拒绝焦散、超近轴域、输入/模式欠采样、过量视场/映射损失。5%映射、1%边缘/模式截断门槛是数值域门禁，精度仍需独立网格收敛；assessment维持INCONCLUSIVE。

新v2项目的manifest.format_version与SQLite.user_version均为2，表结构复用现有单写者/审批/资源/事件链；SystemProject/SystemProposal为独立v2类型。v1继续读写；不原地转换，也不把v2快照写入v1。版本标识和快照类型不一致拒绝打开；旧P1/P2程序拒绝v2。未来迁移必须另行设计一致性备份。

## P5接口

| 命令 | 严格参数 | 结果/权限 |
|---|---|---|
| project.create_compensation | SystemCreate | 宿主，新建明确修配参考v2 |
| measurement.reference | Empty | 宿主，仅严格相同参考夹具可生成合成量测 |
| measurement.preview / import | SystemImport / MeasurementImport | 宿主，≤256KiB；确认expected_sha256后保存原始字节，需当前revision |
| state.estimate | StateEstimateRequest | Job→STATE_ESTIMATE；Execute且已确认计划允许Agent调用，必须引用最新激活测量 |
| compensate.solve | CompensateRequest | Job→COMPENSATE_RESULT；已确认Execute，全部终验通过才产人工审核提案 |
| process.fit_bond | BondTrainingRequest | 宿主，Job→BondModel，无提案 |
| process.solve_tif | TifRequest | 宿主，Job→TIF_REFERENCE，无提案/机床动作 |
| execution.record | ExecutionRecord | 宿主，同步；仅关联已提交P5提案，实际量可null，记录后强制复测 |
| measurement.compare | MeasurementComparison | 宿主，同步；同物理datum/condition/观测配置，INCONCLUSIVE |

量测MeasurementBundle包括snapshot_id、带时区时间、temperature_k、assembly_state、physical_datum_id、condition_id、标定、观测mask和raw/calibration全cov。物理基准声明必须由输入方保证，当前无自动配准。仿射标定的gain与显式单位作用于raw covariance，再加SI标定cov。estimate最多8未知量、32观测；测量轮数0—3为显式请求值。预测状态来源SIMULATED或REFERENCE_EXAMPLE，不能作为实物事实。

资源ref仅可引用当前项目已注册对象；Job结果在job.status的result_ref，CLI run_with_ref和GUI保存该引用。补偿用估计结果ref，不接受测量ref代替。新测量/实际报告使原依赖过期；量测快照必须匹配当前版本。执行后测量acquired_at不得早于报告的observed_at。上下文新增measurements和p5_results，关闭重开保留。

Pose6顺序tx/ty/tz/rx/ry/rz，单位m/m/m/rad/rad/rad。补偿candidate为动作后/固定前预测，predicted_final为固定终态预测；参考工程提交candidate。模型mean、下一次实际cov、预计观测cov分列。TIF响应m/s、驻留s、去除m，不乘像素面积。所有工艺work_order_allowed=false。

## P6接口

| 命令 | 参数 | 结果/权限 |
|---|---|---|
| application.capabilities | Empty | 宿主，无项目亦可；开发资格/模型/检索/数据集/工艺未测状态 |
| knowledge.preview | KnowledgePreview(path) | 宿主，UTF-8 TXT/MD≤256KiB，预览hash/原文/片段数量 |
| knowledge.import | KnowledgeImport | 宿主，当前revision、预览hash及标题/权利人/来源/版本；SourceAsset隔离记录 |
| knowledge.review | KnowledgeReview | 宿主，当前project revision与expected_asset_revision；许可原文/说明/用途必须显式，当前OS用户复核 |
| knowledge.list | Empty | 宿主，当前项目资料元数据，不返回全文 |
| knowledge.search | KnowledgeSearch(query,limit≤6) | 宿主/Agent只读，先按APPROVED+LOCAL_RETRIEVAL过滤；SPARSE_ONLY，带行号/来源/hash |
| project.history | HistoryQuery(before_seq,limit≤50) | 宿主，只读倒序事件摘要及下一页游标 |
| project.report | Empty | 宿主，项目/近期Job/资料权利清单和能力，无知识正文/密钥 |
| project.backup | ProjectPath | 宿主，无运行Compute/Agent任务时复制到新目录，再打开校验全部资源、事件链和项目快照 |
| result.describe | ArtifactParameters | 宿主，当前项目已注册JSON结果→SI单位/状态/门禁摘要；无额外数值计算 |

SourceAsset新事件存储于原events表，文档JSON信封保存原字节base64、原始SHA和片段；许可文本、复核说明独立不可变资源。无新数据库表、无旧项目迁移。重复request_id幂等；资料复核有独立revision。未知许可不能批准，撤销后用途为空；training/redistribution/commercial_use_allowed在该有限接口恒false。

FTS5使用相同ASCII标识符/中文双字分词，最多128资料、4096已批准片段；段落/表格/代码完整块≤5000字符，无跨文件拼接。索引在内存按当前批准版本重建；index_version为批准资产ID/revision/hash摘要，撤销不复用旧缓存。暂无E5 tokenizer/ONNX/向量/RRF，故不宣称完整混合RAG。查询按词元构造参数化MATCH，不执行原文SQL/脚本/网络地址。普通Ask只返回资料引用与项目上下文，明确未调用模型生成答案。

DatasetManifest/Entity仅为后续数据接入的预留Schema，校验实体分组及五个维度不能跨split；未注册成训练工具，无数据时NOT_CONFIGURED，不自动构造空训练集。SourceAsset目前kind仅DOCUMENT；未来DesignTask/ProcessEpisode需实际记录、权利与实体真值接口，另行扩展并验证。

ALG-02：目录扩展至14项（6项可用、8项源码储备）。AlgorithmSpec新增带默认值的status/source_url/license字段；旧目录兼容。AlgorithmPipeline、数值实现、项目存储及执行权限不变。详情见OPEN_SOURCE_ALGORITHMS.md。
