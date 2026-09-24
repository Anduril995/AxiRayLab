import asyncio
import json
import sqlite3

import pytest

from axiraylab.contracts import OpticalModelSnapshot, Request
from axiraylab.persistence import Store, StoreError
from axiraylab.service import Service


def test_commit_transaction_rolls_back(tmp_path):
    s=Store(tmp_path/'p',create=True)
    try:
        p=s.add_proposal(OpticalModelSnapshot(beta_rad=0.),s.put_json({'test':True}),'a'*64)
        a=s.approve(p.id,'a'*64,'operator')
        s.db.execute("CREATE TRIGGER inject_failure BEFORE UPDATE ON project BEGIN SELECT RAISE(ABORT,'injected'); END")
        s.db.commit()
        with pytest.raises(sqlite3.IntegrityError):
            s.commit(a.id,0,'a'*64,'REQ','b'*64)
        assert s.project().active_revision==0
        assert s.db.execute('SELECT count(*) FROM snapshots').fetchone()[0]==1
        assert json.loads(s.db.execute('SELECT json FROM approvals').fetchone()[0])['state']=='ACTIVE'
    finally:
        s.close()


def test_approval_expiry_and_schema_newer(tmp_path):
    path=tmp_path/'p'
    s=Store(path,create=True)
    p=s.add_proposal(OpticalModelSnapshot(),s.put_json({}),'a'*64)
    a=s.approve(p.id,'a'*64,'operator')
    data=a.model_dump(mode='json')
    data['expires_at']=0.
    with s.db:
        s.db.execute('UPDATE approvals SET json=?',(json.dumps(data),))
    with pytest.raises(StoreError):
        s.commit(a.id,0,'a'*64,'REQ','b'*64)
    s.close()
    manifest=json.loads((path/'project.json').read_bytes())
    manifest['format_version']=999
    (path/'project.json').write_text(json.dumps(manifest))
    with pytest.raises(StoreError):
        Store(path)


def test_late_result_cannot_replace_new_revision(tmp_path):
    async def run():
        s=Service()
        try:
            async def call(method,params={},rid='R',revision=0):
                return await s.dispatch(Request(request_id=rid,method=method,params=params,expected_revision=revision).model_dump(mode='json'))
            await call('project.create',{'path':str(tmp_path/'p')},'new')
            job=await call('compensation.solve',rid='solve')
            p=await call('model.propose_patch',{'beta_rad':30e-6},'edit')
            assert await call('model.propose_patch',{'beta_rad':30e-6},'edit')==p
            a=await call('proposal.approve',{'proposal_id':p['id']},'approve')
            await call('project.commit_patch',{'approval_id':a['id']},'commit')
            await s.tasks[job['job_id']]
            assert s.store.project().active_revision==1
            assert s.store.project().snapshot.beta_rad==30e-6
            proposals=[json.loads(r[0]) for r in s.store.db.execute('SELECT json FROM proposals')]
            assert all(p['state']!='REVIEW_READY' for p in proposals)
        finally:
            await s.close()
    asyncio.run(run())
