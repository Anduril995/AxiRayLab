"""本地模型运行时：真实探测、有限候选、所有权及独立冒烟状态。"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

import httpx
import psutil

from axiraylab.config import resolve_user_paths
from axiraylab.contracts import Contract, Hash, action_adapter
from axiraylab.transport import OwnedProcesses, child_env


class Binary(Contract):
    path: str
    sha256: Hash
    backend: Literal['CUDA', 'VULKAN', 'CPU']
    qualified: bool = False


class ModelManifest(Contract):
    model_id: Literal['Qwen/Qwen3.5-9B'] = 'Qwen/Qwen3.5-9B'
    quantization: Literal['Q4_K_M'] = 'Q4_K_M'
    model_path: str
    model_sha256: Hash
    template_path: str
    template_sha256: Hash
    binaries: tuple[Binary, ...]


class HardwareProbe:
    @staticmethod
    def probe():
        gpu = []
        error = None
        exe = shutil.which('nvidia-smi')
        if exe:
            try:
                p = subprocess.run([exe, '--query-gpu=uuid,name,memory.free,driver_version', '--format=csv,noheader,nounits'],
                    capture_output=True, text=True, timeout=5, creationflags=0x08000000 if os.name == 'nt' else 0)
                if p.returncode:
                    error = p.stderr[:500]
                else:
                    for line in p.stdout.splitlines():
                        uid, name, free, driver = [x.strip() for x in line.split(',')]
                        gpu.append(dict(id=uid, name=name, free_gib=float(free)/1024, driver=driver,
                                        evidence='nvidia-smi', runtime_qualified=False))
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                error = str(exc)
        avx2 = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40)) if os.name == 'nt' else None
        return dict(os=os.name, cpu_avx2=avx2, ram_available_gib=psutil.virtual_memory().available/2**30,
                    gpus=gpu, probe_error=error, model_loaded=False)


class RuntimePolicy:
    @staticmethod
    def candidates(hardware, binaries):
        if hardware['cpu_avx2'] is False or hardware['ram_available_gib'] < 12:
            return []
        result = []
        for backend in ('CUDA', 'VULKAN', 'CPU'):
            for binary in binaries:
                if binary.backend != backend or (backend != 'CPU' and not binary.qualified):
                    continue
                if backend == 'CUDA' and not hardware['gpus']:
                    continue
                # 层数只作初始候选，实际载入失败必须进入有限回退。
                if backend != 'CPU':
                    result.append((binary, 8192, 256, 99))
                    result.append((binary, 4096, 128, 16))
                else:
                    result.append((binary, 4096, 128, 0))
        cpu = [x for x in result if x[0].backend == 'CPU']
        return [x for x in result if x[0].backend != 'CPU'][:3] + cpu[:1]


def verified_path(root, relative, digest):
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('E_MODEL_PATH')
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    if h.hexdigest() != digest:
        raise ValueError('E_MODEL_HASH')
    return path


class ModelLauncher:
    def __init__(self, paths=None):
        self.process = None
        self.owned = OwnedProcesses()
        self.client = None
        self.manifest = None
        self.keyfile = None
        self.cancelled = threading.Event()
        self.status = {'state': 'MODEL_MISSING', 'loaded': False, 'smoke_passed': False, 'attempts': []}
        self.paths = paths

    def create_keyfile(self, token):
        paths = self.paths or resolve_user_paths()
        paths.runtime.mkdir(parents=True, exist_ok=True)
        self.keyfile = paths.runtime / (secrets.token_hex(16)+'.key')
        with self.keyfile.open('x', encoding='utf-8') as stream:
            stream.write(token)
        return self.keyfile

    def identity(self):
        return {'model_hash': self.manifest.model_sha256 if self.manifest else None,
                'template_hash': self.manifest.template_sha256 if self.manifest else None,
                'state': self.status['state']}

    def load(self, filename):
        self.cancelled.clear()
        self.stop_process()
        path = Path(filename).resolve()
        self.manifest = ModelManifest.model_validate_json(path.read_bytes())
        model = verified_path(path.parent, self.manifest.model_path, self.manifest.model_sha256)
        template = verified_path(path.parent, self.manifest.template_path, self.manifest.template_sha256)
        hardware = HardwareProbe.probe()
        self.status = {'state':'CANDIDATE', 'hardware':hardware, 'loaded':False, 'smoke_passed':False, 'attempts':[]}
        candidates = RuntimePolicy.candidates(hardware, self.manifest.binaries)
        for binary, ctx, batch, layers in candidates:
            if self.cancelled.is_set():
                break
            attempt = dict(backend=binary.backend, context=ctx, batch=batch, layers=layers)
            self.status['attempts'].append(attempt)
            try:
                exe = verified_path(path.parent, binary.path, binary.sha256)
                flags = 0x08000000 if os.name == 'nt' else 0
                devices = subprocess.run([str(exe), '--list-devices'], capture_output=True, timeout=15,
                                         creationflags=flags, env=child_env())
                attempt['devices'] = devices.stdout.decode('utf-8', errors='replace')[:2000]
                if devices.returncode:
                    raise ValueError('E_BACKEND_ENUMERATION')
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    port = sock.getsockname()[1]
                token = secrets.token_hex(32)
                self.create_keyfile(token)
                args = [str(exe), '--model', str(model), '--alias', 'Qwen/Qwen3.5-9B',
                        '--host', '127.0.0.1', '--port', str(port), '--api-key-file', str(self.keyfile),
                        '--chat-template-file', str(template), '--ctx-size', str(ctx), '--parallel', '1',
                        '--batch-size', str(batch), '--ubatch-size', '64', '--n-gpu-layers', str(layers)]
                self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    cwd=exe.parent, env=child_env(), creationflags=flags, shell=False)
                self.owned.assign(self.process.pid)
                def drain(stream):
                    while stream.read(4096):
                        pass
                for stream in (self.process.stdout, self.process.stderr):
                    threading.Thread(target=drain, args=(stream,), daemon=True).start()
                self.client = httpx.Client(base_url=f'http://127.0.0.1:{port}', headers={'Authorization':'Bearer '+token},
                                           timeout=45, trust_env=False, follow_redirects=False)
                deadline = time.monotonic()+90
                while time.monotonic() < deadline:
                    if self.cancelled.is_set():
                        raise ValueError('E_MODEL_CANCELLED')
                    if self.process.poll() is not None:
                        raise ValueError('E_MODEL_EXIT')
                    try:
                        if self.client.get('/health').status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.2)
                else:
                    raise TimeoutError('E_MODEL_LOAD_TIMEOUT')
                models = self.client.get('/v1/models').json()
                if not any(m.get('id') == 'Qwen/Qwen3.5-9B' for m in models.get('data', [])):
                    raise ValueError('E_MODEL_IDENTITY')
                self.status.update(state='LOADED', loaded=True, backend=binary.backend, context_tokens=ctx)
                self.action('请用finish动作简短用中文说明已准备就绪。', [])
                self.status.update(state='READY', smoke_passed=True)
                return self.status
            except Exception as exc:
                attempt['error'] = str(exc)
                self.stop_process()
        self.status.update(state='UNAVAILABLE', loaded=False, smoke_passed=False)
        return self.status

    def action(self, prompt, tools):
        if self.client is None or self.process.poll() is not None:
            raise ValueError('E_MODEL_MISSING')
        if len(prompt) > 6000:
            raise ValueError('E_CONTEXT_BUDGET')
        messages=[{'role':'system','content':'只输出一个符合Schema的动作。数值只能引用工具结果。允许工具：'+json.dumps(tools, ensure_ascii=False)},
                  {'role':'user','content':prompt}]
        rendered=self.client.post('/apply-template',json={'messages':messages,'chat_template_kwargs':{'enable_thinking':False}})
        rendered.raise_for_status()
        tokens=self.client.post('/tokenize',json={'content':rendered.json()['prompt']})
        tokens.raise_for_status()
        if len(tokens.json()['tokens']) > self.status.get('context_tokens',4096)-1024-512:
            raise ValueError('E_CONTEXT_BUDGET: tokenizer预算超限')
        response = self.client.post('/v1/chat/completions', json={
            'model':'Qwen/Qwen3.5-9B', 'temperature':0, 'max_tokens':1024,
            'chat_template_kwargs':{'enable_thinking':False},
            'messages':messages,
            'response_format':{'type':'json_schema','json_schema':{'name':'AgentAction','schema':action_adapter.json_schema()}}})
        response.raise_for_status()
        return action_adapter.validate_json(response.json()['choices'][0]['message']['content'])

    def stop_process(self):
        if self.client:
            self.client.close()
            self.client = None
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.process = None
        if self.keyfile:
            self.keyfile.unlink(missing_ok=True)
            self.keyfile = None

    def chat(self, messages):
        from axiraylab.online import CHAT_SYSTEM
        if self.client is None or self.process is None or self.process.poll() is not None:
            raise ValueError('E_MODEL_MISSING')
        messages = [{'role': 'system', 'content': CHAT_SYSTEM}] + messages
        rendered = self.client.post('/apply-template', json={'messages': messages,
                                    'chat_template_kwargs': {'enable_thinking': False}})
        rendered.raise_for_status()
        tokens = self.client.post('/tokenize', json={'content': rendered.json()['prompt']})
        tokens.raise_for_status()
        if len(tokens.json()['tokens']) > self.status.get('context_tokens', 4096) - 1536:
            raise ValueError('E_CONTEXT_BUDGET: 请新建对话后重试')
        response = self.client.post('/v1/chat/completions', json={
            'model': 'Qwen/Qwen3.5-9B', 'max_tokens': 1024, 'messages': messages,
            'chat_template_kwargs': {'enable_thinking': False}})
        response.raise_for_status()
        choice = response.json()['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise ValueError('E_MODEL_TOKENS: 回复达到输出上限，请缩短问题')
        text = choice['message'].get('content')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('E_MODEL_EMPTY: 模型未返回正文')
        return {'text': text, 'provider': 'QWEN_LOCAL', 'model': 'Qwen/Qwen3.5-9B'}

    def close(self):
        self.cancelled.set()
        self.stop_process()
        self.owned.close()
