"""在线模型配置、Windows 密钥保护及兼容 API；业务写入仍由 Service 审核。"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import ConfigDict, Field, SecretStr, field_validator, model_validator

from axiraylab.config import settings_lock
from axiraylab.contracts import Contract, action_adapter

CHAT_SYSTEM = ('你是 AxiRayLab 光学设计与装调助手，使用中文回答。'
               '对话只提供建议；计算数值须有实际工具结果依据，不虚构计算、测量或已执行操作。')


class OnlineConfig(Contract):
    revision: int = Field(default=0, ge=0)
    mode: Literal['QWEN_LOCAL', 'ONLINE_API'] = 'QWEN_LOCAL'
    protocol: Literal['ANTHROPIC', 'OPENAI'] = 'ANTHROPIC'
    base_url: str = Field(default='https://ai.zj-computility.com/maas', max_length=2048)
    model: str = Field(default='glm-5.3', min_length=1, max_length=128)
    max_tokens: int = Field(default=2048, ge=64, le=8192)
    timeout_s: int = Field(default=60, ge=5, le=120)

    @field_validator('base_url')
    @classmethod
    def endpoint(cls, value):
        value = value.strip().rstrip('/')
        parts = urlsplit(value)
        if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment):
            raise ValueError('API 地址须为不含凭据、查询参数的 HTTPS 地址')
        return value

    @field_validator('model')
    @classmethod
    def model_name(cls, value):
        if not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError('模型名称无效')
        return value.strip()


class OnlineUpdate(Contract):
    model_config = ConfigDict(hide_input_in_errors=True)
    expected_revision: int = Field(ge=0)
    config: OnlineConfig
    api_key: SecretStr | None = None
    clear_key: bool = False

    @model_validator(mode='after')
    def secret_valid(self):
        if self.api_key is not None:
            key = self.api_key.get_secret_value()
            if self.clear_key or not key or len(key) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in key):
                raise ValueError('密钥格式无效')
        return self


class ChatMessage(Contract):
    role: Literal['user', 'assistant']
    content: str = Field(min_length=1, max_length=12000)


class ChatRequest(Contract):
    provider: Literal['QWEN_LOCAL', 'ONLINE_API'] = 'QWEN_LOCAL'
    messages: tuple[ChatMessage, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode='after')
    def budget(self):
        if sum(len(m.content) for m in self.messages) > 24000:
            raise ValueError('E_CONTEXT_BUDGET: 请新建对话后重试')
        if self.messages[-1].role != 'user':
            raise ValueError('最后一条消息须为用户输入')
        if any(m.role != ('user' if i % 2 == 0 else 'assistant') for i, m in enumerate(self.messages)):
            raise ValueError('对话顺序无效')
        return self


def protect(data: bytes, decrypt=False) -> bytes:
    """DPAPI 绑定当前 Windows 用户；不提供明文落盘回退。"""
    if os.name != 'nt':
        raise ValueError('E_CREDENTIAL_STORE: 当前密钥存储需要 Windows')
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, target = Blob(len(data), buffer), Blob()
    dll = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    fn = dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError('E_CREDENTIAL_STORE: 无法读取或保存当前用户密钥')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


class OnlineStore:
    def __init__(self, paths):
        self.paths = paths
        self.path = paths.root / 'online.json'

    def read(self):
        if not self.path.exists():
            return OnlineConfig(), None
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError()
            data = json.loads(raw)
            config = OnlineConfig.model_validate_json(json.dumps(data['config']))
            encrypted = data.get('credential')
            if encrypted is not None and not isinstance(encrypted, str):
                raise ValueError()
            return config, encrypted
        except (ValueError, KeyError, OSError, TypeError):
            raise ValueError('E_ONLINE_SETTINGS: 在线配置无法读取，原文件已保留') from None

    def describe(self):
        config, encrypted = self.read()
        return {'config': config.model_dump(mode='json'), 'key_saved': bool(encrypted)}

    def key(self):
        _, encrypted = self.read()
        if not encrypted:
            raise ValueError('E_API_KEY: 请配置 API 密钥')
        try:
            return protect(base64.b64decode(encrypted, validate=True), decrypt=True).decode('utf-8')
        except Exception:
            raise ValueError('E_API_KEY: 当前用户无法解密，请重新保存 API 密钥') from None

    def save(self, update):
        self.paths.root.mkdir(parents=True, exist_ok=True)
        with settings_lock(self.paths.root):
            old, encrypted = self.read()
            if old.revision != update.expected_revision:
                raise ValueError('E_SETTINGS_CONFLICT: 请重新读取模型配置')
            if update.clear_key:
                encrypted = None
            elif update.api_key is not None:
                encrypted = base64.b64encode(protect(update.api_key.get_secret_value().encode())).decode()
            elif update.config.base_url != old.base_url and encrypted:
                # 切换服务地址时要求显式填写密钥，避免将旧凭据送至新服务。
                raise ValueError('E_API_KEY: 更换地址时请重新填写密钥或清除已保存密钥')
            config = update.config.model_copy(update={'revision': old.revision + 1})
            data = {'config': config.model_dump(mode='json'), 'credential': encrypted}
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.paths.root,
                                                 prefix='.online-', delete=False) as stream:
                    temporary = Path(stream.name)
                    json.dump(data, stream, ensure_ascii=False, indent=2)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
        return self.describe()


class OnlineModel:
    def __init__(self, config, key, transport=None):
        self.config, self.key = config, key
        self.transport = transport

    def identity(self):
        return {'provider': 'ONLINE_API', 'protocol': self.config.protocol,
                'base_url': self.config.base_url, 'model': self.config.model, 'revision': self.config.revision}

    def request(self, messages, system, action=False):
        cfg = self.config
        base = cfg.base_url if cfg.base_url.endswith('/v1') else cfg.base_url + '/v1'
        body = {'model': cfg.model, 'max_tokens': cfg.max_tokens, 'messages': messages}
        headers = {'Authorization': 'Bearer ' + self.key}
        action_schema = action_adapter.json_schema()
        definitions = action_schema.pop('$defs', {})
        schema = {'type': 'object', '$defs': definitions, 'properties': {'action': action_schema},
                  'required': ['action'], 'additionalProperties': False}
        if cfg.protocol == 'ANTHROPIC':
            url = base + '/messages'
            headers.update({'anthropic-version': '2023-06-01', 'x-api-key': self.key})
            body.update(system=system, thinking={'type': 'disabled'})
            if action:
                body.update(tools=[{'name': 'submit_action', 'description': '提交当前允许的 Agent 动作',
                                    'input_schema': schema}], tool_choice={'type': 'tool', 'name': 'submit_action'})
        else:
            url = base + '/chat/completions'
            body['messages'] = [{'role': 'system', 'content': system}] + messages
            if action:
                body.update(tools=[{'type': 'function', 'function': {'name': 'submit_action',
                                    'description': '提交当前允许的 Agent 动作', 'parameters': schema}}],
                            tool_choice={'type': 'function', 'function': {'name': 'submit_action'}})
        try:
            # 不跟随重定向、不自动重试；响应限长，凭据和服务端原始错误不进入日志。
            with httpx.Client(timeout=cfg.timeout_s, trust_env=False, follow_redirects=False,
                              transport=self.transport) as client:
                with client.stream('POST', url, headers=headers, json=body) as response:
                    if response.status_code != 200:
                        reasons = {401: '密钥无效', 403: '模型或账号无权限', 404: '地址或模型不存在',
                                   429: '请求限流或额度不足'}
                        reason = reasons.get(response.status_code, '服务暂不可用，请检查配置')
                        raise ValueError(f'E_API_HTTP_{response.status_code}: {reason}')
                    raw = bytearray()
                    for part in response.iter_bytes():
                        raw.extend(part)
                        if len(raw) > 512 * 1024:
                            raise ValueError('E_API_RESPONSE: 响应超过大小上限')
            data = json.loads(raw)
        except httpx.TimeoutException:
            raise ValueError('E_API_TIMEOUT: 请求超时，可重试或调整超时时间') from None
        except httpx.HTTPError:
            raise ValueError('E_API_NETWORK: 连接失败，请检查网络和 API 地址') from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError('E_API_RESPONSE: 服务未返回有效 JSON') from None
        try:
            if not isinstance(data, dict):
                raise ValueError('E_API_RESPONSE: 响应结构不符合所选协议')
            if cfg.protocol == 'ANTHROPIC':
                if data.get('stop_reason') == 'max_tokens':
                    raise ValueError('E_API_TOKENS: 回复达到输出上限，请增加最大输出或缩短问题')
                blocks = data['content']
                calls = [b for b in blocks if b['type'] == 'tool_use']
                if action:
                    if len(calls) != 1 or calls[0]['name'] != 'submit_action':
                        raise ValueError('E_MODEL_ACTION: 未返回唯一合法动作')
                    value = calls[0]['input']['action']
                    # 部分兼容网关将嵌套工具对象序列化为JSON字符串，仍使用同一严格契约校验。
                    return action_adapter.validate_json(value if isinstance(value, str) else json.dumps(value))
                text = '\n'.join(b['text'] for b in blocks if b['type'] == 'text')
            else:
                choice = data['choices'][0]
                if choice.get('finish_reason') == 'length':
                    raise ValueError('E_API_TOKENS: 回复达到输出上限，请增加最大输出或缩短问题')
                message = choice['message']
                if action:
                    calls = message.get('tool_calls', [])
                    if len(calls) != 1 or calls[0]['function']['name'] != 'submit_action':
                        raise ValueError('E_MODEL_ACTION: 未返回唯一合法动作')
                    value = json.loads(calls[0]['function']['arguments'])['action']
                    return action_adapter.validate_json(value if isinstance(value, str) else json.dumps(value))
                text = message.get('content')
            if not isinstance(text, str) or not text.strip():
                raise ValueError('E_API_EMPTY: 模型未返回正文，请调整输出上限或模型')
            if len(text) > 12000:
                raise ValueError('E_API_RESPONSE: 回复过长，请缩短问题')
            actual_model = data.get('model')
            if not isinstance(actual_model, str):
                actual_model = cfg.model
            return {'text': text.replace(self.key, '[密钥已隐藏]'), 'model': actual_model.replace(self.key, '[密钥已隐藏]'),
                    'requested_model': cfg.model,
                    'provider': 'ONLINE_API'}
        except (KeyError, IndexError, TypeError):
            raise ValueError('E_API_RESPONSE: 响应结构不符合所选协议') from None
        except ValueError as exc:
            if str(exc).startswith('E_'):
                raise
            raise ValueError('E_MODEL_ACTION: 模型返回动作不符合契约') from None

    def chat(self, messages):
        return self.request(messages, CHAT_SYSTEM)

    def action(self, prompt, tools):
        system = ('只提交一个符合 Schema 的动作，工具和参数必须遵循当前计划。数值只能引用工具结果。'
                  '允许工具：' + json.dumps(tools, ensure_ascii=False))
        return self.request([{'role': 'user', 'content': prompt}], system, action=True)
