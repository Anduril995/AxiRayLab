# API-01 本地与在线模型

用户授权增加在线 API 并提供配置进行真实验证。所有改动属于现有 Python/PySide6 工程，无新增依赖。程序入口：`dist/online-api/AxiRayLab/AxiRayLab.exe`，保留整个目录。

## 使用

1. 右侧 Agent 点“模型与 API 配置”，或打开左侧“模型与 API”。
2. 设置默认模式为本地 Qwen 或在线 API；填写协议、地址、模型名称、密钥、输出上限与超时。
3. 模型名使用普通文本输入框，无预设列表或下拉菜单，可填写服务商提供的任意名称。
4. 保存后点“测试已保存连接”，在 Agent“对话”页发送消息；无需先打开光学项目。
5. “历史会话”可查看并继续之前的对话，启动时恢复最近会话。“新建对话”、切换提供方或保存配置会开启新会话，原历史保留。

本机按用户要求配置 Anthropic 协议、`https://ai.zj-computility.com/maas`、`glm-5.3`；服务实际返回标识为`GLM-5.3-zjsl`，界面显示该名称。其他模型未批量请求，可自由填写。

Anthropic地址拼接`/v1/messages`；已带`/v1`时不重复添加。OpenAI协议使用`/v1/chat/completions`。CC Switch的FABLE/HAIKU/OPUS/SONNET是客户端别名，本软件发送具体模型名。`CLAUDE_CODE_EFFORT_LEVEL=max`属于Claude Code配置，不直接透传给其他模型；Anthropic请求关闭扩展思考，支持普通对话与强制结构化动作。

## 配置与密钥

`online.json`与既有`settings.json`使用相同用户数据目录，各自独立版本和原子保存，旧设置及项目无需迁移。无便携标记时为`%LOCALAPPDATA%/AxiRayLab/online.json`；`AXIRAYLAB_DATA_DIR`或便携配置可改变位置。

当前本机安装使用工作区`.userdata/`作为独立数据目录。源码根目录及EXE旁的`userdata.path`只保存该绝对路径，密钥与会话不放入EXE/发行目录。这样开发工具的Windows AppData重定向与资源管理器启动会读取同一配置。原AppData记录保留。优先级为显式AXIRAYLAB_DATA_DIR、便携模式、安装级userdata.path、默认AppData；无该路径文件的其他安装保持原默认行为。移动数据目录后同步修改路径引用。

重建当前安装后执行：`python tools/configure_user_data.py --dist dist/online-api/AxiRayLab --data .userdata`。路径引用仅用于本机，不将个人`.userdata`打包分发。

密钥通过Windows DPAPI绑定当前用户加密，GUI仅获得是否已保存；留空保持旧密钥，也可勾选清除。地址改变时须重新填写或清除密钥。凭据不进入项目、日志、截图、源码或发行包；换Windows用户/机器需要重新配置。

## 接口与权限

历史采用类似Codex会话的本地JSONL形式：`chat_sessions/CHAT-<id>.jsonl`，第一行session_meta含标题/时间/模型身份，后续每行turn含成对的用户消息与回复。成功响应通过临时文件、fsync、原子替换保存，版本冲突或损坏时保留原文件；失败输入留在编辑框，重试不重复追加。会话不写光学项目，JSONL不含API密钥。界面列出最近100个会话，旧文件不自动删除。单会话512KiB上限，达到上限提示新建。

关闭重开可读取完整历史；继续时只向模型发送预算内最近的完整轮次，最多32条/24000字符，本地还需通过真实tokenizer预算检查。裁剪发送上下文不删除历史。原会话绑定提供方、地址、协议和模型；改变模型后新建对话，避免把其他模型的回复误记为当前模型输出。

GUI/CLI → Service → OnlineModel或ModelLauncher。GUI无直接网络调用。`online.get/save/test`、无状态兼容接口`agent.chat`及持久对话`chat.list/open/send`仅宿主可用，不加入Agent工具白名单。GUI使用chat.send，由Service读取并保存历史。保存配置需版本一致且无未完成Agent任务。请求不跟随重定向、不自动重试，错误信息不回显服务端原文或凭据。

普通聊天仅发送输入及本窗口对话历史，不自动附加项目、文件或知识库。Ask在模型可用时调用模型回答，仅发送用户问题；本地模型缺失时保留既有只读检索。在线失败不自动切换提供方或回放。上下文最多32条消息、24000字符，单条12000字符。

Plan/Execute新增ONLINE_API；模型以submit_action返回AgentAction，经过Pydantic及固定计划的工具名/参数精确匹配。沿用计划与提案审核，不开放自由脚本或任意工具执行。任务记录在线模型配置身份，恢复/调用时核对；数值仍来自Compute，模型不能直接写光学基线。

## 验证

证据在`docs/evidence/online-api/`：专项与全量测试、真实服务多轮上下文、结构化动作、源码/冻结Qt截图与验收记录。HTTP替身测试和真实服务测试分开记录；最终结果见VALIDATION_MATRIX与HANDOFF。

最终全量143项通过（249.16s），109份Schema与ruff通过。源码真实对话、关闭重开续聊以及真实网关结构化动作解析通过。初次GUI请求一次HTTP400的失败记录保留，同配置后续复测成功；不将单次成功解释为服务长期可用性保证。

最终Windows EXE在frozen-release中完成真实对话→退出→重开恢复4条历史→续聊至6条；原光学冻结闭环在frozen-optics-release中通过。build-release为最终干净构建，bundle-release.json确认3个EXE共27项模块与源码一致，installation.json确认不同宿主读取相同配置/历史路径。完整验收及截图均已保存。

OpenAI协议有自动化测试，本轮未向用户端点发起该协议的真实请求。本地Qwen真实推理待GGUF/llama资源；GPU与数据集保持预留。无大模型下载或系统环境修改。
