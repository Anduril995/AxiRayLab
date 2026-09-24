import asyncio
import json

import pytest

from axiraylab.client import Client
from axiraylab.contracts import Request
from axiraylab.persistence import Store, StoreError
from axiraylab.service import Service


def test_import_review_arrays_and_reopen(tmp_path):
    path = tmp_path/'通用 中文.olm'
    with Client() as client:
        context = client.call('project.create_system', {'path': str(path)})
        assert context['project']['snapshot']['schema_version'] == '2.0'
        baseline = client.call('system.export')
        baseline['surfaces'][0]['power_transmission'] = .8
        source = tmp_path/'处方.json'
        source.write_text(json.dumps(baseline), encoding='utf-8')
        proposal = client.call('system.import', {'path': str(source)}, revision=0)
        assert client.call('project.get_context')['project']['active_revision'] == 0
        with pytest.raises(Exception, match='E_APPROVAL'):
            client.call('project.commit_patch', {'approval_id': 'NO-APPROVAL'}, revision=0)
        approval = client.call('proposal.approve', {'proposal_id': proposal['id']}, revision=0)
        client.call('project.commit_patch', {'approval_id': approval['id']}, revision=0)
        result = client.run('system.evaluate', {'channel_id': 'CH1550'}, revision=1)['calculation']
        assert result['received_power_w'] == pytest.approx(.8, abs=1e-12)
        assert result['wave']['coupled_power_w'] == pytest.approx(.8, abs=1e-12)
        assert len(result['resources']) == 11
        assert result['resources']['pupil_field']['dtype'] == '<c16'
        assert result['resources']['ray_positions_m']['frame_id'] == 'WORLD'
        assert not list((path/'cache').glob('COMPUTE-*'))
        client.call('project.save')
    with Client() as reopened:
        context = reopened.call('project.open', {'path': str(path)})
        assert context['project']['active_revision'] == 1
        assert context['project']['snapshot']['surfaces'][0]['power_transmission'] == .8
    with StoreContext(path) as store:
        ref = store.ref(result['resources']['pupil_field']['hash'])
        assert store.read(ref).startswith(b'{')
        assert store.db.execute('PRAGMA user_version').fetchone()[0] == 2


class StoreContext:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.store = Store(self.path)
        return self.store

    def __exit__(self, *args):
        self.store.close()


def test_legacy_project_no_implicit_conversion_and_bad_import(tmp_path):
    with Client() as client:
        client.call('project.create', {'path': str(tmp_path/'legacy')})
        with pytest.raises(Exception, match='E_PROJECT_TYPE'):
            client.call('system.import', {'path': 'anything.json'}, revision=0)
        assert client.call('project.get_context')['project']['snapshot']['schema_version'] == '1.0'
        client.call('project.close')
        client.call('project.create_system', {'path': str(tmp_path/'new')})
        bad = tmp_path/'bad.json'
        bad.write_text('{broken')
        with pytest.raises(Exception):
            client.call('system.import', {'path': str(bad)}, revision=0)
        assert client.call('project.get_context')['project']['active_revision'] == 0
        with pytest.raises(Exception, match='E_CAPABILITY'):
            client.run('compensation.solve', revision=0)


def test_format_mismatch_refused(tmp_path):
    from axiraylab.system_examples import reference_system
    path = tmp_path/'p'
    store = Store(path, create=True, snapshot=reference_system())
    store.close()
    manifest = json.loads((path/'project.json').read_bytes())
    manifest['format_version'] = 1
    (path/'project.json').write_text(json.dumps(manifest))
    with pytest.raises(StoreError, match='E_FORMAT_MISMATCH'):
        Store(path)


def test_generic_agent_analysis_uses_service_without_committing(tmp_path):
    async def run():
        service = Service()
        async def call(method, params=None, principal='user'):
            from axiraylab.contracts import new_id
            request = Request(request_id=new_id('REQ'), method=method, params=params or {})
            return await service.dispatch(request.model_dump(mode='json'), principal=principal,
                                          mode='Execute', plan_confirmed=True)
        try:
            await call('project.create_system', {'path': str(tmp_path/'agent')})
            with pytest.raises(ValueError, match='E_PERMISSION'):
                await call('system.import', {'path': 'unused'}, principal='agent')
            state = await call('agent.start', {'provider': 'REPLAY_TEST', 'permission_mode': 'Execute'})
            await service.agent.running[state['run_id']]
            assert service.agent.status(state['run_id'])['state'] == 'PLAN_REVIEW'
            await call('agent.resume', {'run_id': state['run_id'], 'confirmed': True})
            await service.agent.running[state['run_id']]
            result = service.agent.status(state['run_id'])
            assert result['state'] == 'COMPLETED', result
            assert result['analysis_metrics']['mode_coupling'] == pytest.approx(1., abs=1e-12)
            assert service.store.project().active_revision == 0
        finally:
            await service.close()
    asyncio.run(run())


def test_system_timeout_cleans_staging(tmp_path):
    async def run():
        service = Service(compute_timeout=.001)
        try:
            await service.dispatch(Request(request_id='create', method='project.create_system',
                params={'path': str(tmp_path/'timeout')}).model_dump(mode='json'))
            accepted = await service.dispatch(Request(request_id='trace', method='system.trace', expected_revision=0,
                params={'channel_id': 'CH1550'}).model_dump(mode='json'))
            await service.tasks[accepted['job_id']]
            row = service.store.db.execute('SELECT state FROM jobs WHERE id=?', (accepted['job_id'],)).fetchone()
            assert row[0] == 'TIMED_OUT'
            assert not list((service.store.path/'cache').glob('COMPUTE-*'))
            assert service.store.project().active_revision == 0
        finally:
            await service.close()
    asyncio.run(run())
