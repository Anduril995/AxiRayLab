import asyncio
import json

import pytest

from axiraylab.client import Client
from axiraylab.contracts import Request, new_id
from axiraylab.design_examples import reference_design
from axiraylab.optical_contracts import OpticalSystem
from axiraylab.service import Service


def test_design_service_review_reopen_and_stale_request(tmp_path):
    path = tmp_path/'设计 中文'
    with Client() as client:
        context = client.call('project.create_system', {'path': str(path)})
        system = OpticalSystem.model_validate_json(json.dumps(context['project']['snapshot']))
        req = reference_design(system).model_dump(mode='json')
        result = client.run('design.optimize', req, revision=0)
        assert result['calculation']['feasible'], result
        assert client.call('project.get_context')['project']['active_revision'] == 0
        proposal = client.call('proposal.compare', {'proposal_id': result['proposal_id']})
        assert proposal['candidate']['frames'][-1]['translation_m'][0] == pytest.approx(-.0005, abs=2e-8)
        evidence = client.call('artifact.get', {'ref': proposal['evidence']})
        assert evidence['request'] == req
        approval = client.call('proposal.approve', {'proposal_id': result['proposal_id']}, revision=0)
        client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
        with pytest.raises(Exception, match='SNAPSHOT'):
            client.run('design.optimize', req, revision=1)
        client.call('project.save')
        client.call('project.close')
        reopened = client.call('project.open', {'path': str(path)})
        assert reopened['project']['snapshot'] == proposal['candidate']
        trace = client.run('system.trace', {'channel_id': 'CH1550', 'samples': 32}, revision=1)
        assert trace['calculation']['centroid_m'][0] == pytest.approx(.0005, abs=2e-8)
        assert not list((path/'cache').glob('COMPUTE-*'))


def test_design_agent_plan_proposal_permissions(tmp_path):
    async def run():
        service = Service()
        async def call(method, params=None, principal='user', confirmed=False):
            request = Request(request_id=new_id('REQ'), method=method, params=params or {},
                              expected_revision=service.store.project().active_revision if service.store else None)
            return await service.dispatch(request.model_dump(mode='json'), principal=principal,
                                          mode='Execute', plan_confirmed=confirmed)
        try:
            await call('project.create_system', {'path': str(tmp_path/'agent')})
            req = reference_design(service.store.project().snapshot).model_dump(mode='json')
            with pytest.raises(ValueError, match='PERMISSION'):
                await call('design.optimize', req, principal='agent')
            state = await call('agent.start', {'provider': 'REPLAY_TEST', 'permission_mode': 'Execute', 'design_request': req})
            run_id = state['run_id']
            await service.agent.running[run_id]
            assert service.agent.status(run_id)['state'] == 'PLAN_REVIEW'
            await call('agent.resume', {'run_id': run_id, 'confirmed': True})
            await service.agent.running[run_id]
            state = service.agent.status(run_id)
            assert state['state'] == 'PROPOSAL_REVIEW', state
            assert service.store.project().active_revision == 0
            with pytest.raises(ValueError, match='PERMISSION'):
                await call('proposal.approve', {'proposal_id': state['proposal_id']}, principal='agent', confirmed=True)
            approval = await call('proposal.approve', {'proposal_id': state['proposal_id']})
            await call('agent.resume', {'run_id': run_id, 'confirmed': True, 'approval_id': approval['id']})
            await service.agent.running[run_id]
            assert service.agent.status(run_id)['state'] == 'COMPLETED'
            assert service.store.project().active_revision == 1
        finally:
            await service.close()
    asyncio.run(run())


def test_checkpoint_survives_close_and_can_restart_without_commit(tmp_path):
    path = tmp_path/'checkpoint'
    with Client() as client:
        context = client.call('project.create_system', {'path': str(path)})
        system = OpticalSystem.model_validate_json(json.dumps(context['project']['snapshot']))
        req = reference_design(system).model_dump(mode='json')
        accepted = client.call('design.optimize', req, revision=0)
        assert client.wait_job(accepted['job_id'])['state'] == 'SUCCEEDED'
        checkpoint = client.call('design.checkpoint', {'job_id': accepted['job_id']})
        assert checkpoint['best_feasible']
    with Client() as client:
        client.call('project.open', {'path': str(path)})
        assert client.call('design.checkpoint', {'job_id': accepted['job_id']}) == checkpoint
        restarted = client.call('design.resume', {'job_id': accepted['job_id']}, revision=0)
        job = client.wait_job(restarted['job_id'])
        assert job['state'] == 'SUCCEEDED', job
        result = client.call('artifact.get', {'ref': job['result']})
        assert result['calculation']['feasible']
        assert client.call('project.get_context')['project']['active_revision'] == 0
