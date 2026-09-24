import asyncio

import pytest

from axiraylab.contracts import Request
from axiraylab.service import Service


def test_model_missing_and_plan_cannot_execute(tmp_path):
    async def run():
        s=Service()
        async def call(method,params={},rid='R'):
            return await s.dispatch(Request(request_id=rid,method=method,params=params).model_dump(mode='json'))
        try:
            await call('project.create',{'path':str(tmp_path/'p')})
            with pytest.raises(ValueError,match='E_MODEL_MISSING'):
                await call('agent.start',{'permission_mode':'Execute'})
            state=await call('agent.start',{'permission_mode':'Plan','provider':'REPLAY_TEST'})
            await s.agent.running[state['run_id']]
            with pytest.raises(ValueError,match='E_PERMISSION'):
                await call('agent.resume',{'run_id':state['run_id'],'confirmed':True})
            await call('agent.cancel',{'run_id':state['run_id']})
            assert s.agent.status(state['run_id'])['state']=='CANCELLED'
            assert s.store.project().active_revision==0
        finally:
            await s.close()
    asyncio.run(run())
