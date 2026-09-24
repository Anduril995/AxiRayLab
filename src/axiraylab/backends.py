"""受控适配器注册与持久配置；不从项目文件加载可执行代码。"""
import os
import tempfile

from axiraylab.backend_contracts import BackendConfig, BackendSpec
from axiraylab.config import settings_lock


class Registry:
    def __init__(self):
        self.adapters = {}

    def register(self, spec, adapter):
        if spec.id in self.adapters:
            raise ValueError('E_BACKEND_DUPLICATE')
        self.adapters[spec.id] = (spec, adapter)

    def resolve(self, identity, capability, config):
        if identity not in self.adapters:
            raise ValueError('E_BACKEND_UNKNOWN')
        spec, adapter = self.adapters[identity]
        if identity in config.disabled:
            raise ValueError('E_BACKEND_DISABLED: 模块已停用')
        if capability not in spec.capabilities:
            raise ValueError('E_BACKEND_CAPABILITY: 模块不支持此任务')
        return adapter


def builtin_registry():
    registry = Registry()
    for identity, label, implementation, deployment, capabilities, adapter, inputs, outputs in [
        ('fft-carrier', '载频干涉 · 傅里叶算法', 'ALGORITHM', 'LOCAL', ('fringe.solve',),
         'fringe.solve', 'FringeSolve/1.0', 'FringeResult/1.0'),
        ('qwen-local', '本地模型 · llama.cpp', 'MODEL', 'LOCAL', ('analysis.chat',),
         'QWEN_LOCAL', 'ChatRequest/1.0', 'ChatReply/1.0'),
        ('online-api', '在线模型 · API', 'MODEL', 'ONLINE', ('analysis.chat',),
         'ONLINE_API', 'ChatRequest/1.0', 'ChatReply/1.0'),
    ]:
        registry.register(BackendSpec(id=identity, version='1.0', label=label, implementation=implementation,
                                     deployment=deployment, capabilities=capabilities,
                                     input_contract=inputs, output_contract=outputs), adapter)
    return registry


class BackendStore:
    def __init__(self, paths):
        self.root = paths.root
        self.path = self.root/'backends.json'

    def read(self):
        if not self.path.exists():
            return BackendConfig()
        if self.path.stat().st_size > 65536:
            raise ValueError('E_BACKEND_CONFIG_SIZE')
        return BackendConfig.model_validate_json(self.path.read_bytes())

    def save(self, update, registry):
        with settings_lock(self.root):
            current = self.read()
            if current.revision != update.expected_revision:
                raise ValueError('E_BACKEND_REVISION: 请刷新后保存')
            value = BackendConfig(revision=current.revision+1, disabled=update.disabled,
                                  fringe_backend=update.fringe_backend, analysis_backend=update.analysis_backend)
            if not set(value.disabled) <= registry.adapters.keys():
                raise ValueError('E_BACKEND_UNKNOWN')
            # 允许停用当前选择，但每次调用都必须重新检查启用状态。
            enabled = value.model_copy(update={'disabled': ()})
            registry.resolve(value.fringe_backend, 'fringe.solve', enabled)
            registry.resolve(value.analysis_backend, 'analysis.chat', enabled)
            name = None
            try:
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as stream:
                    name = stream.name
                    stream.write(value.model_dump_json(indent=2).encode('utf-8'))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(name, self.path)
            finally:
                if name and os.path.exists(name):
                    os.unlink(name)
            return value
