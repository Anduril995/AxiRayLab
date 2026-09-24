import pytest

from axiraylab.client import Client
from axiraylab.contracts import ArtifactRef
from axiraylab.evidence import describe_result
from axiraylab.measurement_examples import reference_estimate
from tests.test_knowledge import approve, ingest


def test_backup_copies_resources_rights_and_paginated_history(tmp_path):
    path = tmp_path/'text.md'
    path.write_text('备份保存 system.trace', encoding='utf-8')
    with Client() as client:
        context = client.call('project.create_system', {'path': str(tmp_path/'p')})
        asset = approve(client, ingest(client, path))
        result = client.call('project.backup', {'path': str(tmp_path/'备份 中文')})
        assert result['verified'] and result['artifacts_checked'] >= 4
        with pytest.raises(RuntimeError):
            client.call('project.backup', {'path': str(tmp_path/'备份 中文')})
        assert client.call('project.get_context')['project'] == context['project']
        first = client.call('project.history', {'limit': 1})
        second = client.call('project.history', {'before_seq': first['next_before_seq'], 'limit': 1})
        assert first['events'][0]['seq'] > second['events'][0]['seq']
        client.call('project.close')
        reopened = client.call('project.open', {'path': str(tmp_path/'备份 中文')})
        assert reopened['project'] == context['project']
        hits = client.call('knowledge.search', {'query': '备份保存'})['hits']
        assert hits[0]['source_asset_id'] == asset['asset_id']
        report = client.call('project.report')
        assert report['capabilities']['commercial_release'] is False
        assert 'text' not in report['sources'][0]
        assert report['sources'][0]['reviewer']


def test_capabilities_without_model_and_result_units(tmp_path):
    unspecified = describe_result({'kind': 'EXECUTION_RECORD', 'actual_pose_known': False, 'remeasurement_required': True})
    assert unspecified['rows'][0]['value'] == '摘要未提供；请查看原始记录'
    with Client() as client:
        capabilities = client.call('application.capabilities')
        assert not capabilities['model']['loaded']
        features = {f['id']: f['state'] for f in capabilities['features']}
        assert features['datasets'] == features['embedding'] == 'NOT_CONFIGURED'
        assert features['manufacturing'] == 'DISABLED'
        client.call('project.create_compensation', {'path': str(tmp_path/'p')})
        measurement = client.call('measurement.reference', revision=0)
        import json
        request = reference_estimate(ArtifactRef.model_validate_json(json.dumps(measurement['ref'])))
        result = client.run('state.estimate', request.model_dump(mode='json'), revision=0)
        overview = describe_result(result)
        x = next(row for row in overview['rows'] if row['name'] == 'X')
        assert x['unit'] == 'm' and x['value'] == pytest.approx(100e-6, abs=1e-12)
        assert next(row for row in overview['rows'] if row['name'] == '实物工单')['value'] is False


def test_corrupted_backup_is_not_verified_and_source_survives(tmp_path, monkeypatch):
    import asyncio
    from pathlib import Path

    from axiraylab.contracts import Request, new_id
    from axiraylab.persistence import Store
    from axiraylab.service import Service

    original = Store.save_as
    def corrupt_copy(store, destination):
        path = original(store, destination)
        target = next(p for p in (Path(path)/'objects/sha256').rglob('*') if p.is_file())
        target.write_bytes(b'corrupt')
        return path
    async def run():
        service = Service()
        async def call(method, params):
            return await service.dispatch(Request(request_id=new_id('REQ'), method=method, params=params).model_dump(mode='json'))
        try:
            before = await call('project.create', {'path': str(tmp_path/'source')})
            monkeypatch.setattr(Store, 'save_as', corrupt_copy)
            with pytest.raises(ValueError, match='RESOURCE_SIZE|HASH'):
                await call('project.backup', {'path': str(tmp_path/'bad-copy')})
            service.store.verify()
            assert service.context()['project'] == before['project']
        finally:
            await service.close()
    asyncio.run(run())
