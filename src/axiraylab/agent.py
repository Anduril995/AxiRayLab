"""LangGraph参考任务：持久检查点、两次人工审核及服务端工具权限。"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Literal, TypedDict

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import model_validator

from axiraylab.backend_contracts import FringeSolve
from axiraylab.contracts import Contract, Request, canonical, new_id
from axiraylab.design_contracts import DesignOptimizationRequest
from axiraylab.measurement_contracts import StateEstimateRequest
from axiraylab.process_contracts import CompensateRequest


class AgentStart(Contract):
    prompt: str = '对当前参考光路形成可审核的支撑补偿提案'
    permission_mode: Literal['Ask', 'Plan', 'Execute'] = 'Plan'
    provider: Literal['REPLAY_TEST', 'QWEN_LOCAL', 'ONLINE_API'] = 'QWEN_LOCAL'
    fringe_request: FringeSolve | None = None
    design_request: DesignOptimizationRequest | None = None
    estimate_request: StateEstimateRequest | None = None
    compensate_request: CompensateRequest | None = None

    @model_validator(mode='after')
    def task_kind(self):
        if self.fringe_request and (self.design_request or self.estimate_request or self.compensate_request):
            raise ValueError("E_AGENT_TASK_KIND")
        if (self.design_request and self.estimate_request) or (self.compensate_request and not self.estimate_request):
            raise ValueError('E_AGENT_TASK_KIND')
        return self


class AgentResume(Contract):
    run_id: str
    confirmed: bool = False
    approval_id: str | None = None


class AgentID(Contract):
    run_id: str


class State(TypedDict, total=False):
    business_mode: str
    run_id: str
    prompt: str
    fringe_request: dict
    fringe_result: dict
    permission_mode: str
    provider: str
    started: float
    tools: int
    model_calls: int
    revision: int
    proposal_id: str
    approval_id: str
    state: str
    message: str
    system_analysis: bool
    channel_id: str
    analysis_metrics: dict
    design_request: dict
    estimate_request: dict
    compensate_request: dict
    estimate_ref: dict
    estimate_gate: str
    model_identity: dict


class AgentController:
    def __init__(self, service):
        self.service = service
        self.connection = None
        self.graph = None
        self.running = {}

    async def setup(self):
        if self.graph:
            return
        self.connection = await aiosqlite.connect(self.service.store.path / 'checkpoints.sqlite')
        saver = AsyncSqliteSaver(self.connection)
        await saver.setup()
        builder = StateGraph(State)
        builder.add_node('plan', self.plan)
        builder.add_node('trace', self.trace)
        builder.add_node('solve', self.solve)
        builder.add_node('human_review', self.review)
        builder.add_edge(START, 'plan')
        builder.add_edge('plan', 'trace')
        builder.add_edge('trace', 'solve')
        builder.add_edge('solve', 'human_review')
        builder.add_edge('human_review', END)
        self.graph = builder.compile(checkpointer=saver)

    def persist(self, state):
        with self.service.store.db:
            self.service.store.db.execute('INSERT INTO tasks VALUES(?,?) ON CONFLICT(id) DO UPDATE SET json=excluded.json',
                (state['run_id'], canonical(state).decode()))

    def status(self, run_id):
        row = self.service.store.db.execute('SELECT json FROM tasks WHERE id=?', (run_id,)).fetchone()
        if row is None:
            raise ValueError('E_TASK_MISSING')
        return json.loads(row[0])

    async def start(self, params):
        await self.setup()
        if any(not task.done() for task in self.running.values()):
            raise ValueError('E_AGENT_BUSY')
        for row in self.service.store.db.execute('SELECT json FROM tasks'):
            if json.loads(row[0])['state'] not in ('COMPLETED','FAILED','CANCELLED'):
                raise ValueError('E_AGENT_BUSY: 先结束或取消现有任务')
        if params.provider == 'QWEN_LOCAL' and params.permission_mode != 'Ask' and (
            self.service.runtime is None or self.service.runtime.status['state'] != 'READY'):
            raise ValueError('E_MODEL_MISSING: 导入Qwen本地模型或显式选择测试回放')
        online = self.service.model_for(params.provider) if params.provider == 'ONLINE_API' else None
        from axiraylab.optical_contracts import OpticalSystem
        snapshot = self.service.store.project().snapshot
        generic = isinstance(snapshot, OpticalSystem)
        if params.design_request:
            if not generic:
                raise ValueError('E_PROJECT_TYPE')
            from axiraylab.compute.design import validate_design
            validate_design(snapshot, params.design_request)
        state = dict(run_id=new_id('RUN'), business_mode='Design' if generic else 'Compensate',
            system_analysis=generic, channel_id=snapshot.channels[0].id if generic else '',
            prompt=params.prompt, permission_mode=params.permission_mode,
            provider=params.provider, started=time.time(), tools=0, model_calls=0,
            revision=self.service.store.project().active_revision, state='PLAN_REVIEW',
            message='测试回放：工具动作确定，光学由真实计算生成' if params.provider == 'REPLAY_TEST' else 'Qwen本地任务')
        if params.fringe_request:
            state.update(fringe_request=params.fringe_request.model_dump(mode='json'), system_analysis=True)
        if online:
            state.update(message='在线模型任务', model_identity=online.identity())
        if params.design_request:
            state['design_request'] = params.design_request.model_dump(mode='json')
        if params.estimate_request:
            if not generic:
                raise ValueError('E_PROJECT_TYPE')
            state.update(business_mode='Compensate', estimate_request=params.estimate_request.model_dump(mode='json'))
            if params.compensate_request:
                state['compensate_request'] = params.compensate_request.model_dump(mode='json')
        if params.permission_mode == 'Ask':
            model = online or (self.service.runtime if params.provider == 'QWEN_LOCAL'
                              and self.service.runtime and self.service.runtime.status['state'] == 'READY' else None)
            if model:
                # Ask 只发送用户输入，不自动上传项目、资源或检索资料。
                reply = await asyncio.to_thread(model.chat, [{'role': 'user', 'content': params.prompt}])
                state.update(state='COMPLETED', message=reply['text'], model_calls=1)
                self.persist(state)
                return state
            from axiraylab.integration_contracts import KnowledgeSearch
            from axiraylab.knowledge import Knowledge
            evidence = Knowledge(self.service.store).search(KnowledgeSearch(query=params.prompt[:256] or '项目'))
            state.update(state='COMPLETED', knowledge=evidence,
                         message='只读上下文和资料引用（未调用模型生成答案）：'+json.dumps(
                             {'project': self.service.context()['project'], 'knowledge': evidence}, ensure_ascii=False))
            self.persist(state)
            return state
        self.persist(state)
        self.running[state['run_id']] = asyncio.create_task(self._invoke(state['run_id'], state))
        return state

    async def resume(self, params):
        await self.setup()
        state = self.status(params.run_id)
        if params.run_id in self.running and not self.running[params.run_id].done():
            raise ValueError('E_AGENT_BUSY')
        if not params.confirmed:
            state.update(state='PAUSED_USER')
            self.persist(state)
            return state
        if state['state'] not in ('PLAN_REVIEW', 'PROPOSAL_REVIEW', 'PAUSED_USER'):
            raise ValueError('E_TASK_STATE')
        if state['permission_mode'] != 'Execute':
            raise ValueError('E_PERMISSION: Plan任务只能规划；请用Execute创建执行任务')
        self.running[params.run_id] = asyncio.create_task(self._invoke(params.run_id,
            Command(resume={'confirmed':True, 'approval_id':params.approval_id})))
        return {'run_id':params.run_id, 'state':'RUNNING'}

    async def _invoke(self, run_id, value):
        try:
            result = await self.graph.ainvoke(value, {'configurable':{'thread_id':run_id}, 'recursion_limit':16})
            state = {k:v for k,v in result.items() if k != '__interrupt__'}
            if result.get('__interrupt__'):
                state['state'] = 'PROPOSAL_REVIEW' if state.get('proposal_id') else 'PLAN_REVIEW'
            self.persist(state)
        except Exception as exc:
            state = self.status(run_id)
            state.update(state='PAUSED_BUDGET' if 'BUDGET' in str(exc) else 'FAILED', message=str(exc))
            self.persist(state)

    async def plan(self, state):
        steps = ['system.trace', 'system.evaluate'] if state.get('system_analysis') else [
            'optics.trace', 'compensation.solve', 'proposal.validate', 'project.commit_patch']
        if state.get('design_request'):
            steps = ['system.trace', 'design.optimize', 'proposal.validate', 'project.commit_patch']
        if state.get('estimate_request'):
            steps = ['state.estimate'] + (['compensate.solve', 'proposal.validate', 'project.commit_patch'] if state.get('compensate_request') else [])
        if state.get('fringe_request'):
            steps = ['fringe.solve']
        answer = interrupt({'stage':'PLAN_REVIEW', 'steps':steps, 'channel_id':state.get('channel_id'),
                            'reference_only':True, 'provider':state['provider'], 'design_request': state.get('design_request'),
                            'estimate_request': state.get('estimate_request'), 'compensate_request': state.get('compensate_request'),
                            'fringe_request': state.get('fringe_request')})
        if not answer.get('confirmed'):
            raise ValueError('E_PLAN_NOT_CONFIRMED')
        return {'state':'RUNNING'}

    async def tool(self, state, name, params, step):
        if state['tools'] >= 8 or state['model_calls'] >= 8 or time.time()-state['started'] > 120:
            raise ValueError('E_AGENT_BUDGET')
        if state['provider'] in ('QWEN_LOCAL', 'ONLINE_API'):
            model = self.service.model_for(state['provider'])
            if state['provider'] == 'ONLINE_API' and state.get('model_identity') != model.identity():
                raise ValueError('E_MODEL_CHANGED: 模型配置已改变，请新建任务')
            action = await asyncio.to_thread(model.action,
                state['prompt']+'\n当前只允许执行：'+name+'；参数：'+json.dumps(params, ensure_ascii=False), [name])
            state['model_calls'] += 1
            if action.kind != 'call_tool' or action.tool_name != name or action.arguments != params:
                raise ValueError('E_MODEL_ACTION: 动作不符合当前计划/参数')
        request = Request(request_id=state['run_id']+':'+step, method=name,
                          expected_revision=state['revision'], params=params)
        result = await self.service.dispatch(request.model_dump(mode='json'), principal='agent', mode=state['permission_mode'], plan_confirmed=True)
        state['tools'] += 1
        self.persist(state)
        if 'job_id' in result:
            state['job_id']=result['job_id']
            self.persist(state)
            task = self.service.tasks.get(result['job_id'])
            if task:
                await task
            row = self.service.store.db.execute('SELECT json FROM jobs WHERE id=?', (result['job_id'],)).fetchone()
            job = json.loads(row[0])
            if job['state'] != 'SUCCEEDED':
                raise ValueError('E_TOOL_FAILED: '+str(job.get('error', job['state'])))
            from axiraylab.contracts import ArtifactRef
            value = self.service.store.json(ArtifactRef.model_validate_json(canonical(job['result'])))
            if name in ('state.estimate', 'fringe.solve'):
                value['result_ref'] = job['result']
            return value
        return result

    async def cancel(self, run_id):
        state=self.status(run_id)
        if state['state']=='COMPLETED':
            return state
        if state.get('job_id'):
            self.service.cancelled.add(state['job_id'])
        task=self.running.get(run_id)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        state.update(state='CANCELLED')
        self.persist(state)
        return state

    async def trace(self, state):
        if state.get('fringe_request'):
            result = await self.tool(state, 'fringe.solve', state['fringe_request'], 'fringe')
            state.update(fringe_result=result['result_ref'], message='干涉波前计算与建议已保存')
            return state
        if state.get('estimate_request'):
            result = await self.tool(state, 'state.estimate', state['estimate_request'], 'estimate')
            state.update(estimate_ref=result['result_ref'], estimate_gate=result['calculation']['gate'],
                         message='测量信息门禁：'+result['calculation']['gate'])
            return state
        if state.get('system_analysis'):
            await self.tool(state, 'system.trace', {'channel_id': state['channel_id']}, 'trace')
        else:
            await self.tool(state, 'optics.trace', {}, 'trace')
        return state

    async def solve(self, state):
        if state.get('fringe_request'):
            state.update(state='COMPLETED')
            return state
        if state.get('estimate_request'):
            if state['estimate_gate'] != 'IDENTIFIED' or not state.get('compensate_request'):
                state.update(state='COMPLETED')
                return state
            params = dict(state['compensate_request'], estimate_ref=state['estimate_ref'])
            result = await self.tool(state, 'compensate.solve', params, 'compensate')
            if result.get('proposal_id'):
                state.update(proposal_id=result['proposal_id'], state='PROPOSAL_REVIEW')
            else:
                state.update(state='COMPLETED', message=result['calculation']['gate'])
            return state
        if state.get('design_request'):
            result = await self.tool(state, 'design.optimize', state['design_request'], 'design')
            if result.get('proposal_id'):
                state.update(proposal_id=result['proposal_id'], state='PROPOSAL_REVIEW')
            else:
                state.update(state='COMPLETED', message='设计未产生通过终验的候选：'+result['calculation']['termination'])
            return state
        if state.get('system_analysis'):
            result = await self.tool(state, 'system.evaluate', {'channel_id': state['channel_id']}, 'evaluate')
            wave = result['calculation']['wave']
            state.update(state='COMPLETED', analysis_metrics={name: wave[name] for name in
                ('pupil_power_w', 'far_power_w', 'mode_coupling', 'coupled_power_w', 'assessment')},
                message='通用光路分析完成；未修改项目，未执行设计优化或实物补偿')
            return state
        result = await self.tool(state, 'compensation.solve', {}, 'solve')
        state.update(proposal_id=result['proposal_id'], state='PROPOSAL_REVIEW')
        return state

    async def review(self, state):
        if state.get('system_analysis') and not state.get('proposal_id'):
            return state
        answer = interrupt({'stage':'PROPOSAL_REVIEW','proposal_id':state['proposal_id'], 'requires_real_approval':True})
        if not answer.get('approval_id'):
            raise ValueError('E_APPROVAL_REQUIRED')
        # checkpoint落后于已提交事务时，以业务幂等账本为准，避免重跑旧提案验证。
        committed = self.service.store.db.execute('SELECT response FROM requests WHERE id=?',
            (state['run_id']+':commit',)).fetchone()
        if committed:
            return dict(state, state='COMPLETED')
        # 审批来自宿主用户接口；模型的文字不产生审批记录。
        await self.tool(state, 'proposal.validate', {'proposal_id':state['proposal_id']}, 'validate')
        await self.tool(state, 'project.commit_patch', {'approval_id':answer['approval_id']}, 'commit')
        state.update(state='COMPLETED')
        return state

    async def close(self):
        for task in self.running.values():
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.running.values(), return_exceptions=True)
        if self.connection:
            await self.connection.close()
        self.graph = None
