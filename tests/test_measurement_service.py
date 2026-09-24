import asyncio
import json

import pytest

from axiraylab.cli import compensate_workflow, run_with_ref
from axiraylab.client import Client
from axiraylab.contracts import ArtifactRef, Request, new_id
from axiraylab.measurement_examples import reference_compensate, reference_estimate, reference_measurement
from axiraylab.optical_contracts import OpticalSystem
from axiraylab.service import Service


def ref(data):
    return ArtifactRef.model_validate_json(json.dumps(data))


def test_cross_process_full_compensation_reopens_derived_snapshot(tmp_path):
    with Client() as client:
        result = compensate_workflow(client, tmp_path/'修配 中文')
        assert result['estimate']['calculation']['gate'] == 'IDENTIFIED'
        assert result['compensate']['calculation']['feasible']
        assert result['reopened']['project']['active_revision'] == 1
        assert result['trace']['calculation']['centroid_m'] == pytest.approx([0., 0.], abs=1e-12)
        assert len(result['reopened']['measurements']) == 1
        assert len(result['reopened']['p5_results']) == 2
        record = client.call('execution.record', {'proposal_id': result['compensate']['proposal_id'],
            'actual_pose_delta': None, 'observed_at': '2026-09-22T01:00:00+00:00',
            'source_record': '参考验收：仅报告已操作，实际量未知', 'origin': 'REFERENCE_EXAMPLE'}, revision=1)
        assert not record['actual_pose_known'] and record['remeasurement_required']
        with pytest.raises(RuntimeError, match='REMEASUREMENT_REQUIRED'):
            client.run('state.estimate', result['estimate']['calculation']['request'], revision=1)


def test_measurement_preview_confirmation_and_stale_approval(tmp_path):
    with Client() as client:
        context = client.call('project.create_compensation', {'path': str(tmp_path/'p')})
        system = OpticalSystem.model_validate_json(json.dumps(context['project']['snapshot']))
        bundle = reference_measurement(system)
        path = tmp_path/'测量.json'
        path.write_bytes(bundle.model_dump_json(indent=2).encode('utf-8'))
        preview = client.call('measurement.preview', {'path': str(path)})
        path.write_bytes(bundle.model_dump_json().encode('utf-8'))
        with pytest.raises(RuntimeError, match='CHANGED_SINCE_PREVIEW'):
            client.call('measurement.import', {'path': str(path), 'expected_sha256': preview['sha256']}, revision=0)
        preview = client.call('measurement.preview', {'path': str(path)})
        imported = client.call('measurement.import', {'path': str(path), 'expected_sha256': preview['sha256']}, revision=0)
        assert imported['ref']['hash'] == preview['sha256']
        estimate = run_with_ref(client, 'state.estimate', reference_estimate(ref(imported['ref'])).model_dump(mode='json'), 0)
        request = reference_compensate(ref(estimate['result_ref'])).model_dump(mode='json')
        compensated = client.run('compensate.solve', request, revision=0)
        approval = client.call('proposal.approve', {'proposal_id': compensated['proposal_id']}, revision=0)
        altered = bundle.model_dump(mode='json')
        altered['observations'][0]['raw_value'] = -120.
        path.write_text(json.dumps(altered), encoding='utf-8')
        preview = client.call('measurement.preview', {'path': str(path)})
        client.call('measurement.import', {'path': str(path), 'expected_sha256': preview['sha256']}, revision=0)
        with pytest.raises(RuntimeError, match='APPROVAL_STALE'):
            client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
        with pytest.raises(RuntimeError, match='ESTIMATE_STALE'):
            client.run('compensate.solve', request, revision=0)


def test_agent_compensation_requires_two_reviews(tmp_path):
    async def run():
        service = Service()
        async def call(method, params=None, principal='user'):
            message = Request(request_id=new_id('REQ'), method=method, params=params or {},
                              expected_revision=service.store.project().active_revision if service.store else None)
            return await service.dispatch(message.model_dump(mode='json'), principal=principal,
                                          mode='Execute', plan_confirmed=True)
        try:
            await call('project.create_compensation', {'path': str(tmp_path/'agent')})
            with pytest.raises(ValueError, match='PERMISSION'):
                await call('measurement.reference', principal='agent')
            imported = await call('measurement.reference')
            state = await call('agent.start', {'permission_mode': 'Execute', 'provider': 'REPLAY_TEST',
                'estimate_request': reference_estimate(ref(imported['ref'])).model_dump(mode='json'),
                'compensate_request': reference_compensate(ref(imported['ref'])).model_dump(mode='json')})
            run_id = state['run_id']
            await service.agent.running[run_id]
            assert service.agent.status(run_id)['state'] == 'PLAN_REVIEW'
            await call('agent.resume', {'run_id': run_id, 'confirmed': True})
            await service.agent.running[run_id]
            state = service.agent.status(run_id)
            assert state['state'] == 'PROPOSAL_REVIEW', state
            assert service.store.project().active_revision == 0
            approval = await call('proposal.approve', {'proposal_id': state['proposal_id']})
            await call('agent.resume', {'run_id': run_id, 'confirmed': True, 'approval_id': approval['id']})
            await service.agent.running[run_id]
            assert service.agent.status(run_id)['state'] == 'COMPLETED'
            assert service.store.project().active_revision == 1
        finally:
            await service.close()
    asyncio.run(run())
