# 第三方来源与分发边界

本项目新增代码与参考包关系见SOURCE_MAP.json。原包README明确允许本项目修改/嵌入/扩展其新编参考代码；原资料不改名或混入发行启动依赖。

开发便携包通过tools/assemble_portable.py从实际安装distribution提取LICENSE/COPYING/NOTICE文件并生成DEPENDENCIES.json，包含开发环境库存以便复核；不能把库存中的每个包都理解为产品运行依赖。uv.lock是实际完整解析锁，pyproject将dev与运行依赖分开。

主要组件：NumPy/SciPy（BSD）、Optiland（MIT；材料数据库的来源另行保留）、Prysm（MIT）、PyQtGraph（MIT）、VTK（BSD）、Pydantic/LangGraph（MIT）、Python（PSF）。PySide6/Shiboken为Qt for Python，具体模块适用LGPL/GPL/商业条款。当前动态DLL方式保留Qt模块和许可文件；正式商业发行前仍须完成组件级许可证、可替换性及源代码提供义务审查。

Windows VC运行库采用项目Qt包配套版本，记录来源，不从全局Conda/其它工具拷贝旧版本。Windows系统ICU由受支持OS提供，不随包复制。llama.cpp及Qwen权重本开发包未附，未来导入/发行须记录二进制/模型/模板哈希、版本、许可证及实际验证。

此文件与自动清单是开发资产登记，尚未完成完整客户发行的法律审核/SBOM签核。完整商业分发门槛保持未通过。
