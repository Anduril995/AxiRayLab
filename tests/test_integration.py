import asyncio
import sys
import time

import pytest

from axiraylab.cli import reference_workflow
from axiraylab.client import Client
from axiraylab.contracts import Request, new_id
from axiraylab.service import Service


def test_real_process_roundtrip(tmp_path):
    with Client() as client:
        result = reference_workflow(client,tmp_path/'真实 中文.olm')
        assert result['reopened']['project']['active_revision'] == 2
        a = result['baseline']['calculation']['metrics'][0]['value_si']
        b = result['changed']['calculation']['metrics'][0]['value_si']
        assert abs(b) > abs(a)*1.9
        assert result['compensation']['calculation']['feasible']


def test_agent_permissions_unknown_tool(tmp_path):
    async def run():
        s = Service()
        try:
            await s.dispatch(Request(request_id='new',method='project.create',params={'path':str(tmp_path/'p')}).model_dump(mode='json'))
            for method,params in [('proposal.approve',{'proposal_id':'p'}),('optics.trace',{}),('unregistered.tool',{})]:
                with pytest.raises(ValueError):
                    await s.dispatch(Request(request_id=new_id('R'),method=method,params=params,expected_revision=0).model_dump(mode='json'),
                                     principal='agent',mode='Ask')
        finally:
            await s.close()
    asyncio.run(run())


@pytest.mark.parametrize('fault,expected', [('sleep','TIMED_OUT'),('crash','FAILED'),('cancel','CANCELLED')])
def test_worker_faults(tmp_path,fault,expected):
    async def run():
        program = 'import time; time.sleep(20)' if fault != 'crash' else 'raise SystemExit(7)'
        s = Service(compute_command=[sys.executable,'-c',program],compute_timeout=.4 if fault=='sleep' else 15)
        try:
            await s.dispatch(Request(request_id='new',method='project.create',params={'path':str(tmp_path/'p')}).model_dump(mode='json'))
            response = await s.dispatch(Request(request_id='trace',method='optics.trace',expected_revision=0).model_dump(mode='json'))
            if fault=='cancel':
                s.cancelled.add(response['job_id'])
            await s.tasks[response['job_id']]
            state = s.store.db.execute('SELECT state FROM jobs').fetchone()[0]
            assert state == expected
            assert s.store.project().active_revision == 0
        finally:
            await s.close()
    asyncio.run(run())


def test_replay_two_real_approval_gates(tmp_path):
    with Client() as c:
        c.call('project.create',{'path':str(tmp_path/'agent.olm')})
        state = c.call('agent.start',{'permission_mode':'Execute','provider':'REPLAY_TEST'})
        run_id = state['run_id']
        def wait_state(target):
            deadline=time.monotonic()+90
            while time.monotonic()<deadline:
                state=c.call('agent.status',{'run_id':run_id})
                if state['state']==target:
                    return state
                if state['state']=='FAILED':
                    raise AssertionError(state)
                time.sleep(.15)
            raise AssertionError(state)
        wait_state('PLAN_REVIEW')
        time.sleep(.3)
        c.call('agent.resume',{'run_id':run_id,'confirmed':True})
        state=wait_state('PROPOSAL_REVIEW')
        assert c.call('project.get_context')['project']['active_revision']==0
        a=c.call('proposal.approve',{'proposal_id':state['proposal_id']},revision=0)
        c.call('agent.resume',{'run_id':run_id,'confirmed':True,'approval_id':a['id']})
        wait_state('COMPLETED')
        assert c.call('project.get_context')['project']['active_revision']==1
