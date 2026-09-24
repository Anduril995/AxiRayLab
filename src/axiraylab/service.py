"""应用事实唯一写入进程；GUI、CLI及Agent共用这里的命令路由。"""
from __future__ import annotations

import asyncio
import getpass
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

from axiraylab.algorithm_contracts import AlgorithmUpdate
from axiraylab.backend_contracts import (
    BackendUpdate,
    FringeCompute,
    FringeExplain,
    FringeImport,
    FringeSolve,
    FringeView,
)
from axiraylab.backends import BackendStore, builtin_registry
from axiraylab.chat_history import ChatHistory, ChatSend, ChatSessionID
from axiraylab.config import SettingsStore, SettingsUpdate, resolve_user_paths
from axiraylab.contracts import (
    ArtifactParameters,
    CommitParameters,
    CompensationResult,
    ComputeRequest,
    EditParameters,
    Empty,
    Job,
    JobID,
    OpticalModelSnapshot,
    ProjectPath,
    ProposalID,
    Request,
    SolveParameters,
    canonical,
    content_hash,
    new_id,
)
from axiraylab.design_contracts import DesignCompute, DesignOptimizationRequest
from axiraylab.integration_contracts import (
    HistoryQuery,
    KnowledgeImport,
    KnowledgePreview,
    KnowledgeReview,
    KnowledgeSearch,
)
from axiraylab.measurement_contracts import (
    MeasurementBundle,
    MeasurementComparison,
    MeasurementImport,
    StateEstimateCompute,
    StateEstimateRequest,
    StateEstimateResult,
)
from axiraylab.online import ChatRequest, OnlineModel, OnlineStore, OnlineUpdate
from axiraylab.optical_contracts import (
    FramePatch,
    OpticalSystem,
    SystemAnalysis,
    SystemCompute,
    SystemCreate,
    SystemImport,
)
from axiraylab.persistence import Store
from axiraylab.process_contracts import (
    BondFitCompute,
    BondModel,
    BondTrainingRequest,
    CompensateCompute,
    CompensateRequest,
    CompensateResult,
    ExecutionRecord,
    TifCompute,
    TifRequest,
    TifResult,
)
from axiraylab.transport import MAX_MESSAGE, AsyncPipeReader, OwnedProcesses, child_env, command, encode

# 工具名称保持手册；宿主UI命令与模型可调用工具分开授权。
SCHEMAS = {
    'backend.list': Empty, 'backend.save': BackendUpdate,
    'algorithm.list': Empty, 'algorithm.get': Empty, 'algorithm.save': AlgorithmUpdate,
    'fringe.import': FringeImport, 'fringe.example': Empty, 'fringe.solve': FringeSolve,
    'fringe.history': Empty, 'fringe.view': FringeView, 'fringe.explain': FringeExplain,
    'project.create': ProjectPath, 'project.open': ProjectPath, 'project.save_as': ProjectPath,
    'project.get_context': Empty, 'project.close': Empty, 'project.save': Empty,
    'model.propose_patch': EditParameters, 'optics.trace': Empty, 'compensation.solve': SolveParameters,
    'proposal.validate': ProposalID, 'proposal.compare': ProposalID, 'proposal.approve': ProposalID,
    'project.commit_patch': CommitParameters, 'job.get': JobID, 'job.cancel': JobID,
    'artifact.get': ArtifactParameters, 'runtime.status': Empty, 'service.shutdown': Empty,
    'settings.get': Empty, 'settings.save': SettingsUpdate,
    'project.create_system': SystemCreate, 'system.import': SystemImport, 'system.export': Empty,
    'project.create_compensation': SystemCreate, 'measurement.reference': Empty,
    'system.frame_patch': FramePatch, 'system.trace': SystemAnalysis, 'system.evaluate': SystemAnalysis,
    'design.optimize': DesignOptimizationRequest,
    'design.checkpoint': JobID, 'design.resume': JobID,
    'measurement.preview': SystemImport, 'measurement.import': MeasurementImport,
    'state.estimate': StateEstimateRequest, 'compensate.solve': CompensateRequest,
    'process.fit_bond': BondTrainingRequest, 'process.solve_tif': TifRequest,
    'measurement.compare': MeasurementComparison, 'execution.record': ExecutionRecord,
    'knowledge.preview': KnowledgePreview, 'knowledge.import': KnowledgeImport,
    'knowledge.review': KnowledgeReview, 'knowledge.list': Empty, 'knowledge.search': KnowledgeSearch,
    'project.history': HistoryQuery, 'project.report': Empty, 'project.backup': ProjectPath,
    'application.capabilities': Empty, 'result.describe': ArtifactParameters,
    'online.get': Empty, 'online.save': OnlineUpdate, 'online.test': Empty, 'agent.chat': ChatRequest,
    'chat.list': Empty, 'chat.open': ChatSessionID, 'chat.send': ChatSend,
}
AGENT_READ = {'algorithm.list', 'algorithm.get', 'backend.list', 'fringe.history', 'fringe.view','project.get_context', 'proposal.compare', 'runtime.status', 'knowledge.search'}
AGENT_EXECUTE = AGENT_READ | {'fringe.solve','optics.trace', 'compensation.solve', 'proposal.validate', 'project.commit_patch',
                            'system.trace', 'system.evaluate', 'design.optimize', 'state.estimate', 'compensate.solve'}


class Service:
    def __init__(self, emit=None, compute_command=None, compute_timeout=90):
        self.store = None
        self.emit = emit or (lambda value: None)
        self.owned = OwnedProcesses()
        self.tasks = {}
        self.processes = {}
        self.cancelled = set()
        self.semaphore = asyncio.Semaphore(1)
        self.compute_command = compute_command
        self.compute_timeout = compute_timeout
        self.sequence = 0
        self.stopping = False
        self.runtime = None
        self.runtime_task = None
        self.agent = None
        self.settings_store = None
        self.model_busy = False
        self.backend_registry = builtin_registry()

    def online_store(self):
        return OnlineStore(self.settings().paths)

    def model_for(self, provider):
        config = BackendStore(self.settings().paths).read()
        self.backend_registry.resolve({'ONLINE_API': 'online-api', 'QWEN_LOCAL': 'qwen-local'}.get(provider, provider),
                                      'analysis.chat', config)
        if provider == 'ONLINE_API':
            store = self.online_store()
            return OnlineModel(store.read()[0], store.key())
        if provider != 'QWEN_LOCAL' or self.runtime is None or self.runtime.status['state'] != 'READY':
            raise ValueError('E_MODEL_MISSING: 请先在模型配置中加载本地模型')
        return self.runtime

    def settings(self):
        if self.settings_store is None:
            self.settings_store = SettingsStore(resolve_user_paths())
        return self.settings_store

    def dependency_hash(self):
        value = {'snapshot': self.store.project().snapshot, 'engine': version('optiland'),
            'application': '1.0.0', 'policy': 'reference-no-manufacture-1', 'process': 'rigid-reference-1',
            'provider': self.runtime.identity() if self.runtime else {'state': 'MODEL_MISSING'}}
        measurements = self.measurement_history()
        if measurements:
            value['measurement_history'] = [m['ref']['hash'] for m in measurements]
        executions = [json.loads(r[0]) for r in self.store.db.execute('SELECT payload FROM events')
                      if json.loads(r[0])['kind'] == 'EXECUTION_REPORTED']
        if executions:
            value['execution_history'] = executions
        return content_hash(value)

    def measurement_history(self):
        return [event['payload'] for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq')
                if (event := json.loads(row[0]))['kind'] == 'MEASUREMENT_IMPORTED']

    def registered_json(self, ref):
        if self.store.ref(ref.hash) != ref:
            raise ValueError('E_RESOURCE_REFERENCE')
        return self.store.json(ref)

    def require_fresh_measurement(self):
        for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq DESC'):
            kind = json.loads(row[0])['kind']
            if kind == 'MEASUREMENT_IMPORTED':
                return
            if kind == 'EXECUTION_REPORTED':
                raise ValueError('E_REMEASUREMENT_REQUIRED: 实际动作记录后必须导入新量测，不能使用指令值代替')

    def revision_gate(self, expected):
        if expected is None or expected != self.store.project().active_revision:
            raise ValueError('E_REVISION_CONFLICT: 必须提交当前expected_revision')

    async def dispatch(self, raw, principal='user', mode='Execute', plan_confirmed=False):
        request = Request.model_validate_json(canonical(raw))
        method = request.method
        from axiraylab.agent import AgentID, AgentResume, AgentStart
        SCHEMAS.update({'agent.start':AgentStart, 'agent.resume':AgentResume, 'agent.status':AgentID, 'agent.cancel':AgentID,
                        'runtime.import':ProjectPath})
        if method not in SCHEMAS:
            raise ValueError('E_TOOL_UNKNOWN')
        try:
            params = SCHEMAS[method].model_validate_json(canonical(request.params))
        except ValueError:
            if method == 'online.save':
                raise ValueError('E_ONLINE_CONFIG: 请检查地址、模型名、密钥和配置数值') from None
            if method in ('chat.send', 'chat.open', 'agent.chat'):
                raise ValueError('E_CHAT_INPUT: 请检查消息长度、顺序和会话标识') from None
            raise
        if principal == 'agent':
            allowed = AGENT_EXECUTE if mode == 'Execute' and plan_confirmed else AGENT_READ
            if method not in allowed:
                raise ValueError('E_PERMISSION: 该模式/计划不允许此工具')
        if method == 'service.shutdown':
            self.stopping = True
            return {'stopping': True}
        if method == 'backend.list':
            from axiraylab.fringe_service import modules
            return modules(self)
        if method == 'algorithm.list':
            from axiraylab.algorithm_library import catalogue
            return {'algorithms': [spec.model_dump(mode='json') for spec in catalogue()]}
        if method == 'backend.save':
            if self.model_busy or any(not t.done() for t in self.tasks.values()):
                raise ValueError('E_BUSY: 请等待当前任务完成')
            BackendStore(self.settings().paths).save(params, self.backend_registry)
            from axiraylab.fringe_service import modules
            return modules(self)
        if method == 'online.get':
            return self.online_store().describe()
        if method in ('chat.list', 'chat.open', 'chat.send'):
            history = ChatHistory(self.settings().paths)
            if method == 'chat.list':
                return history.list()
            if method == 'chat.open':
                return history.describe(history.read(params.session_id))
            if self.model_busy:
                raise ValueError('E_MODEL_BUSY: 请等待当前对话完成')
            model = self.model_for(params.provider)
            identity = model.identity()
            if params.provider == 'ONLINE_API':
                identity = {k: v for k, v in identity.items() if k != 'revision'}
            rows, messages = history.prepare(params, identity)
            self.model_busy = True
            try:
                reply = await asyncio.to_thread(model.chat, messages)
                # 凭据即使被手工粘贴到输入中，也不保存进会话文件。
                if params.provider == 'ONLINE_API':
                    params = params.model_copy(update={'text': params.text.replace(model.key, '[密钥已隐藏]')})
                    rows[0]['title'] = rows[0]['title'].replace(model.key, '[密钥已隐藏]')
                session = history.append(rows, params, reply)
                return {'session': session, 'reply': reply}
            finally:
                self.model_busy = False
        if method == 'online.save':
            if self.model_busy:
                raise ValueError('E_MODEL_BUSY: 请等待当前对话完成')
            if self.store and any(json.loads(r[0])['state'] not in ('COMPLETED', 'FAILED', 'CANCELLED')
                                  for r in self.store.db.execute('SELECT json FROM tasks')):
                raise ValueError('E_AGENT_BUSY: 请先完成或取消当前 Agent 任务再修改模型配置')
            return self.online_store().save(params)
        if method in ('agent.chat', 'online.test'):
            if self.model_busy:
                raise ValueError('E_MODEL_BUSY: 请等待当前对话完成')
            provider = params.provider if method == 'agent.chat' else 'ONLINE_API'
            messages = ([{'role': m.role, 'content': m.content} for m in params.messages]
                        if method == 'agent.chat' else [{'role': 'user', 'content': '请简短回复：AxiRayLab连接成功'}])
            model = self.model_for(provider)
            self.model_busy = True
            try:
                return await asyncio.to_thread(model.chat, messages)
            finally:
                self.model_busy = False
        if method == 'application.capabilities':
            from axiraylab.evidence import capabilities
            return capabilities(self.runtime)
        if method in ('settings.get', 'settings.save'):
            store = self.settings()
            settings = store.load() if method == 'settings.get' else store.save(params)
            return {'paths': store.paths.describe(), 'settings': settings.model_dump(mode='json'),
                    'notice': '设置仅保存路径；不会自动打开项目、加载模型或批准动作。'}
        if method == 'runtime.status':
            from axiraylab.runtime import HardwareProbe
            return {'hardware': HardwareProbe.probe(), 'model': self.runtime.status if self.runtime else
                    {'state': 'MODEL_MISSING', 'model_id': 'Qwen/Qwen3.5-9B', 'loaded': False},
                    'manual_optics_available': True}
        if method == 'runtime.import':
            from axiraylab.runtime import ModelLauncher
            if self.runtime is None:
                self.runtime = ModelLauncher(paths=self.settings().paths)
            if self.runtime_task and not self.runtime_task.done():
                raise ValueError('E_MODEL_BUSY')
            async def load():
                try:
                    await asyncio.to_thread(self.runtime.load, params.path)
                except Exception as exc:
                    self.runtime.status.update(state='UNAVAILABLE',loaded=False,smoke_passed=False,error=str(exc))
            self.runtime.status.update(state='LOADING')
            self.runtime_task=asyncio.create_task(load())
            return {'state':'LOADING','notice':'通过runtime.status查看载入与回退结果'}
        if method in ('project.create', 'project.open', 'project.create_system', 'project.create_compensation'):
            if any(not t.done() for t in self.tasks.values()):
                raise ValueError('E_BUSY: 先取消或等待计算')
            if self.store:
                if self.agent:
                    await self.agent.close()
                    self.agent = None
                self.store.close()
                self.store = None
            from axiraylab.measurement_examples import reference_compensation_system
            from axiraylab.system_examples import reference_system
            self.store = Store(params.path, create=method != 'project.open', name=params.name,
                               snapshot=reference_compensation_system() if method == 'project.create_compensation' else
                               (reference_system() if method == 'project.create_system' else None))
            return self.context()
        if self.store is None:
            raise ValueError('E_NO_PROJECT')
        if method in ('algorithm.get', 'algorithm.save'):
            from axiraylab.algorithm_library import save_selection, selection
            return selection(self.store) if method == 'algorithm.get' else save_selection(self.store, params)
        if method.startswith('fringe.'):
            from axiraylab.fringe_service import dispatch
            return await dispatch(self, method, params, request)
        if method.startswith('knowledge.'):
            from axiraylab.knowledge import Knowledge, preview
            knowledge = Knowledge(self.store)
            if method == 'knowledge.preview':
                return preview(params.path)[0]
            if method == 'knowledge.list':
                return {'assets': [a.model_dump(mode='json') for a in knowledge.assets().values()],
                        'scope': 'PROJECT', 'mode': 'SPARSE_ONLY'}
            if method == 'knowledge.search':
                return knowledge.search(params)
            old = self.store.cached(request.request_id, content_hash(request))
            if old is not None:
                return old
            self.revision_gate(request.expected_revision)
            asset = knowledge.ingest(params) if method == 'knowledge.import' else knowledge.review(params)
            result = asset.model_dump(mode='json')
            with self.store.db:
                self.store.event('SOURCE_ASSET', result)
                self.store.db.execute('INSERT INTO requests VALUES(?,?,?)',
                    (request.request_id, content_hash(request), canonical(result).decode()))
            return result
        if method in ('project.history', 'project.report', 'result.describe'):
            from axiraylab.evidence import describe_result, history, report
            if method == 'project.history':
                return history(self.store, params)
            if method == 'project.report':
                return report(self.store, self.runtime)
            return describe_result(self.registered_json(params.ref))
        if method == 'project.backup':
            if any(not t.done() for t in self.tasks.values()) or (self.agent and any(not t.done() for t in self.agent.running.values())):
                raise ValueError('E_BUSY: 备份前等待或暂停任务')
            self.store.verify()
            path = self.store.save_as(params.path)
            backup = Store(path)
            try:
                backup.verify()
                if backup.project() != self.store.project():
                    raise ValueError('E_BACKUP_MISMATCH')
                count = backup.db.execute('SELECT count(*) FROM artifacts').fetchone()[0]
            finally:
                backup.close()
            return {'path': path, 'verified': True, 'artifacts_checked': count,
                    'project_id': self.store.project().id, 'revision': self.store.project().active_revision}
        if method == 'measurement.compare':
            from axiraylab.compute.measurement import compare_measurements
            before = MeasurementBundle.model_validate_json(canonical(self.registered_json(params.before_ref)))
            after = MeasurementBundle.model_validate_json(canonical(self.registered_json(params.after_ref)))
            return compare_measurements(before, after, params.cross_covariance_si)
        if method == 'execution.record':
            old = self.store.cached(request.request_id, content_hash(request))
            if old is not None:
                return old
            self.revision_gate(request.expected_revision)
            proposal = self.store.proposal(params.proposal_id)
            evidence = self.store.json(proposal.evidence)
            if evidence.get('kind') != 'COMPENSATE_RESULT' or proposal.state != 'COMMITTED':
                raise ValueError('E_EXECUTION_PROPOSAL: 仅关联已提交的参考补偿提案，不授权实物加工')
            ref = self.store.put_json(params)
            result = {'kind': 'EXECUTION_RECORD', 'record_ref': ref.model_dump(mode='json'), 'proposal_id': proposal.id,
                      'actual_pose_known': params.actual_pose_delta is not None, 'remeasurement_required': True,
                      'actor': getpass.getuser(), 'observed_at': params.observed_at}
            with self.store.db:
                self.store.event('EXECUTION_REPORTED', result)
                self.store.db.execute('INSERT INTO requests VALUES(?,?,?)', (request.request_id, content_hash(request), canonical(result).decode()))
            return result
        if method == 'measurement.reference':
            self.revision_gate(request.expected_revision)
            old = self.store.cached(request.request_id, content_hash(request))
            if old is not None:
                return old
            from axiraylab.measurement_examples import reference_measurement
            bundle = reference_measurement(self.store.project().snapshot)
            raw = canonical(bundle)
            ref = self.store._put(raw)
            result = {'id': bundle.id, 'ref': ref.model_dump(mode='json'), 'origin': bundle.origin,
                      'snapshot_id': bundle.snapshot_id, 'source_sha256': ref.hash}
            with self.store.db:
                self.store.event('MEASUREMENT_IMPORTED', result)
                self.store.db.execute('INSERT INTO requests VALUES(?,?,?)', (request.request_id, content_hash(request), canonical(result).decode()))
            return result
        if method in ('measurement.preview', 'measurement.import'):
            model = self.store.project().snapshot
            if not isinstance(model, OpticalSystem):
                raise ValueError('E_PROJECT_TYPE')
            if method == 'measurement.import':
                old = self.store.cached(request.request_id, content_hash(request))
                if old is not None:
                    return old
                self.revision_gate(request.expected_revision)
            with Path(params.path).open('rb') as stream:
                raw = stream.read(256*1024+1)
            if len(raw) > 256*1024:
                raise ValueError('E_MEASUREMENT_SIZE')
            bundle = MeasurementBundle.model_validate_json(raw)
            for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq DESC'):
                event = json.loads(row[0])
                if event['kind'] == 'EXECUTION_REPORTED':
                    acquired = datetime.fromisoformat(bundle.acquired_at.replace('Z', '+00:00'))
                    observed = datetime.fromisoformat(event['payload']['observed_at'].replace('Z', '+00:00'))
                    if acquired < observed:
                        raise ValueError('E_REMEASUREMENT_TIME')
                    break
            from axiraylab.compute.measurement import validate_measurement
            values, covariance, observations = validate_measurement(model, bundle)
            digest = hashlib.sha256(raw).hexdigest()
            preview = {'measurement_id': bundle.id, 'sha256': digest, 'origin': bundle.origin,
                       'valid_ids': [o.id for o in observations], 'values_si': values.tolist(),
                       'covariance_si': covariance.tolist(), 'metadata': bundle.model_dump(mode='json')}
            if method == 'measurement.preview':
                return preview
            if digest != params.expected_sha256:
                raise ValueError('E_MEASUREMENT_CHANGED_SINCE_PREVIEW')
            ref = self.store._put(raw)
            result = {'id': bundle.id, 'ref': ref.model_dump(mode='json'), 'origin': bundle.origin,
                      'snapshot_id': bundle.snapshot_id, 'source_sha256': digest}
            with self.store.db:
                self.store.event('MEASUREMENT_IMPORTED', result)
                self.store.db.execute('INSERT INTO requests VALUES(?,?,?)', (request.request_id, content_hash(request), canonical(result).decode()))
            return result
        if method in ('design.checkpoint', 'design.resume'):
            checkpoint = self.design_checkpoint(params.job_id)
            if method == 'design.checkpoint':
                return checkpoint
            self.revision_gate(request.expected_revision)
            row = self.store.db.execute('SELECT state FROM jobs WHERE id=?', (params.job_id,)).fetchone()
            if row is None or row[0] in ('QUEUED', 'RUNNING'):
                raise ValueError('E_DESIGN_RESUME_BUSY')
            payload = checkpoint['request']
            starts = [c['values'] for c in checkpoint['best_feasible']]
            if checkpoint['best_infeasible']:
                starts.append(checkpoint['best_infeasible']['values'])
            payload['approved_starts'] = starts[:5]
            return await self.dispatch(request.model_copy(update={'method': 'design.optimize', 'params': payload}).model_dump(mode='json'))
        if method.startswith('agent.'):
            from axiraylab.agent import AgentController
            if self.agent is None:
                self.agent = AgentController(self)
            if method == 'agent.start':
                return await self.agent.start(params)
            if method == 'agent.resume':
                return await self.agent.resume(params)
            if method == 'agent.cancel':
                return await self.agent.cancel(params.run_id)
            return self.agent.status(params.run_id)
        if method == 'project.get_context':
            return self.context()
        if method == 'system.export':
            if not isinstance(self.store.project().snapshot, OpticalSystem):
                raise ValueError('E_PROJECT_TYPE')
            return self.store.project().snapshot.model_dump(mode='json')
        if method == 'project.close':
            if any(not t.done() for t in self.tasks.values()):
                raise ValueError('E_BUSY')
            if self.agent:
                await self.agent.close()
                self.agent = None
            self.store.close()
            self.store = None
            return {'closed': True}
        if method == 'project.save':
            self.store.verify()
            return {'saved': True, 'revision': self.store.project().active_revision}
        if method == 'project.save_as':
            if any(not t.done() for t in self.tasks.values()):
                raise ValueError('E_BUSY')
            return {'path': self.store.save_as(params.path)}
        if method == 'artifact.get':
            registered = self.store.ref(params.ref.hash)
            if registered != params.ref:
                raise ValueError('E_RESOURCE_REFERENCE')
            return self.store.json(registered)
        if method in ('job.get', 'job.cancel'):
            row = self.store.db.execute('SELECT json FROM jobs WHERE id=?', (params.job_id,)).fetchone()
            if row is None:
                raise ValueError('E_JOB_MISSING')
            if method == 'job.cancel':
                self.cancelled.add(params.job_id)
                process = self.processes.get(params.job_id)
                if process and process.returncode is None:
                    try:
                        process.stdin.write(encode({'cancel': True}))
                        await process.stdin.drain()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
            return json.loads(row[0])
        if method == 'proposal.compare':
            return self.store.proposal(params.proposal_id).model_dump(mode='json')
        if method == 'project.commit_patch':
            return self.store.commit(params.approval_id, request.expected_revision, self.dependency_hash(),
                                     request.request_id, content_hash(request))
        if method in ('proposal.approve', 'model.propose_patch', 'system.import', 'system.frame_patch'):
            old = self.store.cached(request.request_id, content_hash(request))
            if old is not None:
                return old
        self.revision_gate(request.expected_revision)
        if method == 'proposal.approve':
            return self.store.approve(params.proposal_id, self.dependency_hash(), getpass.getuser(),
                request.request_id, content_hash(request)).model_dump(mode='json')
        if method in ('system.import', 'system.frame_patch'):
            if not isinstance(self.store.project().snapshot, OpticalSystem):
                raise ValueError('E_PROJECT_TYPE: 先新建通用光路项目')
            if method == 'system.import':
                with Path(params.path).open('rb') as stream:
                    raw = stream.read(512*1024+1)
                if len(raw) > 512*1024:
                    raise ValueError('E_IMPORT_SIZE')
                candidate = OpticalSystem.model_validate_json(raw)
                if any(f.calibration_ref or f.covariance_ref for f in candidate.frames):
                    raise ValueError('E_IMPORT_RESOURCE: 该版本不导入外部标定/协方差资源')
                candidate = candidate.model_copy(update={'id': new_id('SYS')})
                imported = self.store.put_json(json.loads(raw))
                details = {'kind': 'NEUTRAL_IMPORT_PREVIEW', 'source_hash': hashlib.sha256(raw).hexdigest(),
                           'source_artifact': imported.model_dump(mode='json')}
            else:
                from axiraylab.adapters.system_optics import patched_frame
                candidate = patched_frame(self.store.project().snapshot, params)
                details = {'kind': 'FRAME_PATCH_PREVIEW', 'patch': params.model_dump(mode='json')}
            evidence = self.store.put_json(details)
            return self.store.add_proposal(candidate, evidence, self.dependency_hash(),
                request_id=request.request_id, input_hash=content_hash(request)).model_dump(mode='json')
        if method == 'model.propose_patch':
            if isinstance(self.store.project().snapshot, OpticalSystem):
                raise ValueError('E_PROJECT_TYPE: 通用光路请使用处方导入/坐标提案')
            data = self.store.project().snapshot.model_dump(mode='python')
            data.update(beta_rad=params.beta_rad, id=new_id('S'))
            candidate = OpticalModelSnapshot.model_validate(data)
            evidence = self.store.put_json({'kind': 'REFERENCE_PARAMETER_EDIT', 'beta_rad': params.beta_rad})
            return self.store.add_proposal(candidate, evidence, self.dependency_hash(),
                request_id=request.request_id, input_hash=content_hash(request)).model_dump(mode='json')
        if method == 'proposal.validate':
            p = self.store.proposal(params.proposal_id)
            if p.state not in ('REVIEW_READY',) or p.dependency_hash != self.dependency_hash():
                raise ValueError('E_PROPOSAL_STALE_OR_INVALID')
            model = p.candidate
            operation = 'optics.trace'
        else:
            model = self.store.project().snapshot
            operation = method
        options = params.model_dump(exclude={'schema_version'}) if method == 'compensation.solve' else {}
        if isinstance(model, OpticalSystem):
            if operation == 'optics.trace':
                operation = 'system.trace'
            if operation not in ('system.trace', 'system.evaluate', 'design.optimize', 'state.estimate', 'compensate.solve',
                                 'process.fit_bond', 'process.solve_tif'):
                raise ValueError('E_CAPABILITY: 通用光路实测补偿属于P5')
            analysis = params if isinstance(params, SystemAnalysis) else SystemAnalysis(channel_id=model.channels[0].id)
            staging = self.store.path / 'cache' / new_id('COMPUTE')
            if operation == 'state.estimate':
                self.require_fresh_measurement()
                history = self.measurement_history()
                if not history or params.measurement_ref.hash != history[-1]['ref']['hash']:
                    raise ValueError('E_MEASUREMENT_NOT_ACTIVE')
                bundle = MeasurementBundle.model_validate_json(canonical(self.registered_json(params.measurement_ref)))
                if bundle.snapshot_id != model.id:
                    raise ValueError('E_MEASUREMENT_SNAPSHOT')
                compute = StateEstimateCompute(snapshot=model, measurement=bundle, request=params)
            elif operation == 'compensate.solve':
                self.require_fresh_measurement()
                estimate = StateEstimateResult.model_validate_json(canonical(self.registered_json(params.estimate_ref)['calculation']))
                history = self.measurement_history()
                if estimate.base_snapshot != model.id or not history or estimate.measurement_ref.hash != history[-1]['ref']['hash']:
                    raise ValueError('E_ESTIMATE_STALE')
                bond = None
                if params.bond_model_ref:
                    bond = BondModel.model_validate_json(canonical(self.registered_json(params.bond_model_ref)['calculation']))
                compute = CompensateCompute(snapshot=model, estimate=estimate, request=params, bond_model=bond)
            elif operation == 'process.fit_bond':
                if params.frame_id not in {f.id for f in model.frames}:
                    raise ValueError('E_BOND_FRAME')
                compute = BondFitCompute(request=params)
            elif operation == 'process.solve_tif':
                surface = next((s for s in model.surfaces if s.id == params.surface_id), None)
                if surface is None or surface.frame_id != params.frame_id:
                    raise ValueError('E_TIF_SURFACE_FRAME')
                element = next(e for e in model.elements if surface.id in e.surface_ids)
                if element.state != 'UNCOATED_LOOSE':
                    raise ValueError('E_TIF_PHYSICAL_STATE')
                compute = TifCompute(request=params)
            elif operation == 'design.optimize':
                from axiraylab.compute.design import validate_design
                validate_design(model, params)
                compute = DesignCompute(snapshot=model, design=params, output_directory=str(staging))
            else:
                compute = SystemCompute(operation=operation, snapshot=model, analysis=analysis, output_directory=str(staging))
        else:
            compute = ComputeRequest.model_validate_json(canonical(dict(operation=operation, snapshot=model.model_dump(mode='json'), **options)))
        old = self.store.cached(request.request_id, content_hash(request))
        if old:
            return old
        job = Job(id=new_id('JOB'), request_id=request.request_id, snapshot_id=model.id, state='QUEUED')
        response = {'job_id': job.id, 'status': 'ACCEPTED'}
        with self.store.db:
            self.store.set_job(job.model_dump(mode='json'))
            self.store.db.execute('INSERT INTO requests VALUES(?,?,?)', (request.request_id, content_hash(request), canonical(response).decode()))
        dependency = self.dependency_hash()
        self.tasks[job.id] = asyncio.create_task(self._compute(job, compute, dependency))
        return response

    def context(self):
        p = self.store.project()
        proposals = [json.loads(r[0]) for r in self.store.db.execute('SELECT json FROM proposals')]
        design_jobs = []
        for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq DESC'):
            event = json.loads(row[0])
            if event['kind'] == 'DESIGN_STARTED':
                design_jobs.append(event['payload']['job_id'])
                if len(design_jobs) == 20:
                    break
        p5_results = [event['payload'] for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq DESC')
                      if (event := json.loads(row[0]))['kind'] == 'P5_RESULT'][:20]
        return {'project': p.model_dump(mode='json'), 'proposals': proposals,
                'measurements': self.measurement_history(),
                'p5_results': p5_results,
                'design_jobs': design_jobs,
                'capabilities': {'reference_only': True, 'manufacturing': False,
                                 'wave': isinstance(p.snapshot, OpticalSystem),
                                 'neutral_system': isinstance(p.snapshot, OpticalSystem)},
                'path': str(self.store.path)}

    def _event(self, job, heartbeat=False):
        self.sequence += 1
        self.emit({'protocol_version': '1.0', 'message_type': 'EVENT', 'job_id': job['id'],
                   'event_seq': self.sequence, 'event_type': 'JOB_HEARTBEAT' if heartbeat else 'JOB_FINISHED',
                   'payload': job})

    async def _compute(self, job, request, dependency):
        data = job.model_dump(mode='json')
        process = None
        async with self.semaphore:
            try:
                if job.id in self.cancelled:
                    data['state'] = 'CANCELLED'
                    return
                data['state'] = 'RUNNING'
                with self.store.db:
                    self.store.set_job(data)
                self._event(data, True)
                if isinstance(request, (SystemCompute, DesignCompute)):
                    Path(request.output_directory).mkdir(exist_ok=False)
                if isinstance(request, DesignCompute):
                    with self.store.db:
                        self.store.event('DESIGN_STARTED', {'job_id': job.id, 'directory': Path(request.output_directory).name})
                process = await asyncio.create_subprocess_exec(*(self.compute_command or command('compute')),
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    env=child_env(), limit=MAX_MESSAGE,
                    creationflags=0x08000000 if os.name == 'nt' else 0)
                self.owned.assign(process.pid)
                self.processes[job.id] = process

                async def drain_logs():
                    while block := await process.stderr.read(4096):
                        sys.stderr.write(block.decode('utf-8', errors='replace'))

                logs = asyncio.create_task(drain_logs())
                process.stdin.write(encode(request))
                await process.stdin.drain()
                output = asyncio.create_task(process.stdout.readline())
                started = time.monotonic()
                cancel_at = None
                while not output.done():
                    await asyncio.wait({output}, timeout=.1)
                    elapsed = time.monotonic()-started
                    if job.id in self.cancelled:
                        cancel_at = cancel_at or time.monotonic()
                        if time.monotonic()-cancel_at >= 5:
                            data['state'] = 'CANCELLED'
                            break
                    if elapsed > self.compute_timeout:
                        data['state'] = 'TIMED_OUT'
                        break
                    if isinstance(request, FringeCompute):
                        stages = sorted(Path(request.output_directory).glob('*.stage'))
                        if stages:
                            data['stage'] = stages[-1].read_text(encoding='utf-8')[:100]
                    if int(elapsed*10) % 20 == 0:
                        self._event(data, True)
                if data['state'] in ('CANCELLED', 'TIMED_OUT'):
                    process.kill()
                elif job.id in self.cancelled:
                    data['state'] = 'CANCELLED'
                else:
                    line = await output
                    if not line.endswith(b'\n') or len(line) > MAX_MESSAGE:
                        raise ValueError('E_WORKER_PROTOCOL')
                    response = json.loads(line)
                    if not response['ok']:
                        raise ValueError(response['error'])
                    value = response['result']
                    if isinstance(request, FringeCompute):
                        from axiraylab.fringe_service import import_result
                        value = import_result(self, value, request, job.id)
                    if isinstance(request, SystemCompute):
                        value = self._import_system_result(value, request, job.id)
                    if isinstance(request, DesignCompute):
                        from axiraylab.design_contracts import DesignResult
                        value = DesignResult.model_validate_json(canonical(value)).model_dump(mode='json')
                        self._validate_design_result(value, request)
                    if isinstance(request, StateEstimateCompute):
                        estimated = StateEstimateResult.model_validate_json(canonical(value))
                        if estimated.base_snapshot != request.snapshot.id or estimated.request != request.request:
                            raise ValueError('E_ESTIMATE_RESULT_ID')
                        value = estimated.model_dump(mode='json')
                    if isinstance(request, CompensateCompute):
                        compensated = CompensateResult.model_validate_json(canonical(value))
                        if compensated.base_snapshot != request.snapshot.id or compensated.request != request.request:
                            raise ValueError('E_COMPENSATE_RESULT_ID')
                        if compensated.feasible and (compensated.candidate is None or compensated.after is None or
                                not compensated.after.feasible or compensated.worst_case_margin is None or compensated.worst_case_margin < 0 or
                                len(compensated.uncertainty_cases) != request.request.uncertainty_samples or
                                any(not c.feasible or c.samples != 64 for c in compensated.uncertainty_cases)):
                            raise ValueError('E_COMPENSATE_RESULT_VALIDATION')
                        value = compensated.model_dump(mode='json')
                    if isinstance(request, BondFitCompute):
                        value = BondModel.model_validate_json(canonical(value)).model_dump(mode='json')
                    if isinstance(request, TifCompute):
                        value = TifResult.model_validate_json(canonical(value)).model_dump(mode='json')
                    evidence = self.store.put_json(value)
                    proposal = None
                    if isinstance(request, CompensateCompute) and value['feasible']:
                        proposal = self.store.add_proposal(compensated.candidate, evidence, dependency,
                                                          feasible=dependency == self.dependency_hash())
                    if isinstance(request, DesignCompute) and value['feasible']:
                        from axiraylab.compute.design import apply_values
                        candidate = apply_values(request.snapshot, request.design.variables, value['candidate_values'])
                        proposal = self.store.add_proposal(candidate, evidence, dependency,
                                                          feasible=dependency == self.dependency_hash())
                    if request.operation == 'compensation.solve':
                        result = CompensationResult.model_validate_json(canonical(value))
                        stale = dependency != self.dependency_hash()
                        proposal = self.store.add_proposal(result.candidate, evidence, dependency,
                                                          feasible=result.feasible and not stale)
                    # 光线数组用受控资源引用；UI不以渲染数组作为下一轮计算输入。
                    trace = value.get('after') or value
                    if 'points_m' in trace:
                        rays = self.store.put_array(trace['points_m'], 'm', 'WORLD', ('vertex', 'xyz'), job.id)
                        value = dict(value, ray_artifact=rays.model_dump(mode='json'))
                    wrapped = self.store.put_json({'calculation': value, 'proposal_id': proposal.id if proposal else None})
                    if isinstance(request, FringeCompute):
                        with self.store.db:
                            self.store.event('FRINGE_RESULT', {'job_id': job.id, 'ref': wrapped.model_dump(mode='json')})
                    if isinstance(request, (StateEstimateCompute, CompensateCompute, BondFitCompute, TifCompute)):
                        with self.store.db:
                            self.store.event('P5_RESULT', {'job_id': job.id, 'operation': request.operation,
                                'ref': wrapped.model_dump(mode='json'), 'base_snapshot': job.snapshot_id})
                    data.update(state='SUCCEEDED', result=wrapped.model_dump(mode='json'))
                try:
                    process.stdin.close()
                    await asyncio.wait_for(process.wait(), 3)
                except TimeoutError:
                    process.kill()
                    await process.wait()
                await logs
                if not output.done():
                    output.cancel()
            except asyncio.CancelledError:
                data.update(state='CANCELLED',error='User cancelled Agent task')
            except Exception as exc:
                data.update(state='FAILED', error=str(exc))
            finally:
                if process and process.returncode is None:
                    process.kill()
                    await process.wait()
                with self.store.db:
                    self.store.set_job(data)
                    self.store.event('JOB_'+data['state'], {'job_id': job.id})
                self.processes.pop(job.id, None)
                self._event(data)
                if isinstance(request, (SystemCompute, DesignCompute, FringeCompute)):
                    staging = Path(request.output_directory)
                    if isinstance(request, DesignCompute) and (staging/'checkpoint.json').is_file():
                        checkpoint = self.store.put_json(json.loads((staging/'checkpoint.json').read_bytes()))
                        with self.store.db:
                            self.store.event('DESIGN_CHECKPOINT', {'job_id': job.id, 'evidence': checkpoint.model_dump(mode='json')})
                    if staging.exists() and staging.resolve().parent == (self.store.path/'cache').resolve():
                        shutil.rmtree(staging)

    def design_checkpoint(self, job_id):
        for row in self.store.db.execute('SELECT payload FROM events ORDER BY seq DESC'):
            event = json.loads(row[0])
            payload = event['payload']
            if payload.get('job_id') != job_id:
                continue
            if event['kind'] == 'DESIGN_CHECKPOINT':
                return self.store.json(self.store.ref(payload['evidence']['hash']))
            if event['kind'] == 'DESIGN_STARTED':
                directory = (self.store.path/'cache'/payload['directory']).resolve()
                if directory.parent != (self.store.path/'cache').resolve():
                    raise ValueError('E_DESIGN_CHECKPOINT_PATH')
                path = directory/'checkpoint.json'
                if path.is_file() and not path.is_symlink() and path.stat().st_size <= 1024*1024:
                    return json.loads(path.read_bytes())
        raise ValueError('E_DESIGN_CHECKPOINT_MISSING: 尚无已完成评估')

    def _validate_design_result(self, value, request):
        from axiraylab.compute.design import apply_values
        req = request.design
        if (value.get('kind') != 'DESIGN_RESULT' or value.get('base_snapshot') != request.snapshot.id or
                value.get('request_hash') != content_hash(req) or value.get('request') != req.model_dump(mode='json')):
            raise ValueError('E_DESIGN_RESULT_ID')
        if not 0 <= value['evaluations'] <= req.max_evaluations:
            raise ValueError('E_DESIGN_RESULT_BUDGET')
        if value['feasible']:
            values = value['candidate_values']
            if len(values) != len(req.variables) or any(not v.lower <= x <= v.upper for v, x in zip(req.variables, values)):
                raise ValueError('E_DESIGN_RESULT_BOUNDS')
            best = next((c for c in value['candidates'] if c['values'] == values), None)
            if best is None or not best['validation']['feasible'] or min(best['validation']['margins']) < 0:
                raise ValueError('E_DESIGN_RESULT_VALIDATION')
            if best['validation']['samples'] != req.sampling_policy.validation_samples or value['before'] is None:
                raise ValueError('E_DESIGN_RESULT_GRID')
            for evaluation in (best['evaluation'], best['validation']):
                scenarios = req.scenario_set if evaluation is best['evaluation'] else (*req.scenario_set, *req.validation_scenarios)
                if [s['scenario_id'] for s in evaluation['scenarios']] != ['NOMINAL', *[s.id for s in scenarios]]:
                    raise ValueError('E_DESIGN_RESULT_SCENARIOS')
                for scenario in evaluation['scenarios']:
                    if scenario.get('error') or set(scenario['channels']) != set(req.channel_ids):
                        raise ValueError('E_DESIGN_RESULT_CHANNELS')
                    rules = {r.id: r for r in req.requirements.hard_constraints}
                    expected_ids = set(rules) | {r.id for r in req.requirements.frame_separations}
                    if {r['id'] for r in scenario['constraints']} != expected_ids:
                        raise ValueError('E_DESIGN_RESULT_CONSTRAINTS')
                    for row in scenario['constraints']:
                        if row['signed_margin'] < 0 or row['assessment'] != 'PASS':
                            raise ValueError('E_DESIGN_RESULT_CONSTRAINTS')
                        if row['id'] in rules:
                            rule = rules[row['id']]
                            metric = scenario['channels'][rule.channel_id][rule.metric]
                            margin = (rule.limit-metric if rule.sense == 'UPPER' else metric-rule.limit)-rule.guard
                            if margin < 0 or row['value'] != metric or row['signed_margin'] != margin:
                                raise ValueError('E_DESIGN_RESULT_MARGIN')
            apply_values(request.snapshot, req.variables, values)

    def _import_system_result(self, result, request, job_id):
        import numpy as np

        from axiraylab.optical_contracts import SystemWorkerResult
        result = SystemWorkerResult.model_validate_json(canonical(result)).model_dump(mode='json')
        if result['summary']['snapshot_id'] != request.snapshot.id or result['summary']['channel_id'] != request.analysis.channel_id:
            raise ValueError('E_WORKER_RESULT_ID')
        directory = Path(request.output_directory).resolve()
        resources = {}
        allowed = {'ray_positions_m', 'ray_directions', 'opl_m', 'ray_power_w', 'ray_valid',
                   'pupil_field', 'opd_m', 'pupil_mask', 'far_field', 'theta_rad', 'received_field'}
        units = {'ray_positions_m': 'm', 'ray_directions': '1', 'opl_m': 'm', 'ray_power_w': 'W', 'ray_valid': '1',
                 'pupil_field': 'sqrt(W)/m', 'opd_m': 'm', 'pupil_mask': '1', 'far_field': 'sqrt(W)/rad',
                 'theta_rad': 'rad', 'received_field': 'sqrt(W)/m'}
        n = request.analysis.samples
        far_n = n*request.analysis.padding
        expected_shapes = {name: [n*n] for name in ('opl_m', 'ray_power_w', 'ray_valid')}
        expected_shapes.update({name: [n*n, 3] for name in ('ray_positions_m', 'ray_directions')})
        expected_shapes.update({name: [n, n] for name in ('pupil_field', 'opd_m', 'pupil_mask', 'received_field')})
        expected_shapes.update(far_field=[far_n, far_n], theta_rad=[far_n])
        entries = result['staged_arrays']
        required = allowed if request.operation == 'system.evaluate' else {
            'ray_positions_m', 'ray_directions', 'opl_m', 'ray_power_w', 'ray_valid'}
        if {entry['name'] for entry in entries} != required or len(entries) != len(required):
            raise ValueError('E_WORKER_RESOURCES')
        for entry in entries:
            name = entry['name']
            if name not in allowed or name in resources or entry['filename'] != name+'.npy':
                raise ValueError('E_WORKER_RESOURCE_NAME')
            expected_dtype = '<c16' if name in ('pupil_field', 'far_field', 'received_field') else '<f8'
            expected_frame = 'WORLD' if name in ('ray_positions_m', 'ray_directions') else result['summary']['reference_frame_id']
            if (entry['unit'] != units[name] or entry['shape'] != expected_shapes[name] or
                    entry['dtype'] != expected_dtype or entry['frame_id'] != expected_frame):
                raise ValueError('E_WORKER_RESOURCE_METADATA')
            path = directory / entry['filename']
            if path.is_symlink() or path.resolve().parent != directory or path.stat().st_size > 16*1024*1024:
                raise ValueError('E_WORKER_RESOURCE_PATH')
            if hashlib.sha256(path.read_bytes()).hexdigest() != entry['sha256']:
                raise ValueError('E_WORKER_RESOURCE_HASH')
            array = np.load(path, allow_pickle=False, mmap_mode='r')
            if array.dtype.str not in ('<f8', '<c16') or list(array.shape) != entry['shape'] or array.dtype.str != entry['dtype']:
                raise ValueError('E_WORKER_RESOURCE_TYPE')
            axes = ('ray', 'xyz') if name in ('ray_positions_m', 'ray_directions') else (
                ('theta_y', 'theta_x') if name == 'far_field' else (
                ('theta',) if name == 'theta_rad' else (('y', 'x') if array.ndim == 2 else ('ray',))))
            resources[name] = self.store.put_array(array, entry['unit'], entry['frame_id'], axes, job_id).model_dump(mode='json')
            del array
        return dict(result['summary'], resources=resources)

    async def close(self):
        if self.agent:
            await self.agent.close()
        for job_id, task in self.tasks.items():
            if not task.done():
                self.cancelled.add(job_id)
        for process in self.processes.values():
            if process.returncode is None:
                process.kill()
        if self.tasks:
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        if self.runtime:
            self.runtime.close()
        if self.runtime_task:
            await asyncio.gather(self.runtime_task,return_exceptions=True)
        self.owned.close()
        if self.store:
            self.store.close()
            self.store = None


async def serve():
    def emit(value):
        sys.stdout.buffer.write(encode(value))
        sys.stdout.buffer.flush()
    service = Service(emit)
    reader = AsyncPipeReader(sys.stdin.buffer)
    try:
        while not service.stopping:
            raw = await reader.read()
            if raw is None:
                break
            try:
                result = await service.dispatch(raw)
                response = {'status': 'OK', 'result': result}
            except Exception as exc:
                response = {'status': 'ERROR', 'error': str(exc)}
            emit(dict(response, message_type='RESPONSE', protocol_version='1.0', request_id=raw.get('request_id')))
    finally:
        await service.close()


def main():
    asyncio.run(serve())
