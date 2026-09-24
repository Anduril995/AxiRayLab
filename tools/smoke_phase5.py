"""P5冻结程序：补偿审核重开、固定模型及真实OSQP便携验收。"""
import json
import os
import subprocess
import uuid
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client

root = Path(__file__).resolve().parents[1]
dist = root/'dist/phase5/AxiRayLab'
evidence = root/'docs/evidence/phase5/gui'
evidence.mkdir(parents=True, exist_ok=True)
scratch = root/'.runtime'/('P5 中文 '+uuid.uuid4().hex)
scratch.mkdir(parents=True)
flag, userdata = dist/'portable.flag', dist/'userdata'
if flag.exists() or userdata.exists():
    raise SystemExit('P5验收要求独立构建目录无用户数据')
os.environ.pop('AXIRAYLAB_DATA_DIR', None)
os.environ['LOCALAPPDATA'] = str(scratch/'local')
os.environ['PYTHONUTF8'] = '1'


def frozen_command(role):
    return [str(dist/('AxiRayService.exe' if role == 'service' else 'AxiRayCompute.exe')), role]


transport.command = frozen_command
flag.touch(exist_ok=False)
try:
    with Client() as client:
        settings = client.call('settings.get')
        assert settings['paths']['source'] == 'PORTABLE'
        client.call('project.create', {'path': str(scratch/'legacy')})
        legacy = client.run('optics.trace', revision=0)
        assert legacy['calculation']['engine_version'].startswith('optiland-')
    project = scratch/'修配.olm'
    process = subprocess.Popen([str(dist/'AxiRayLab.exe'), 'gui', '--compensate-smoke', str(project),
        '--evidence', str(evidence)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        code = process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert code == 0, f'GUI exit={code}'
    workflow = json.loads((evidence/'gui-workflow.json').read_text(encoding='utf-8'))
    assert workflow['estimate']['calculation']['gate'] == 'IDENTIFIED'
    assert workflow['compensate']['calculation']['feasible']
    assert workflow['reopened']['project']['active_revision'] == 1
    assert max(abs(x) for x in workflow['trace']['calculation']['centroid_m']) < 1e-12
    assert (evidence/'gui.png').is_file()
    with Client() as client:
        context = client.call('project.open', {'path': str(project)})
        assert context['project']['snapshot'] == workflow['reopened']['project']['snapshot']
        assert len(context['measurements']) == 1 and len(context['p5_results']) == 2
        tif_params = json.loads((root/'examples/p5_tif_template.json').read_bytes())
        tif = client.run('process.solve_tif', tif_params, revision=1)
        assert tif['calculation']['feasible'] and not tif.get('proposal_id')
        assert max(abs(a-b) for a, b in zip(tif['calculation']['dwell_s'], (2., 3.))) < 1e-6
        blocked = client.run('process.solve_tif', dict(tif_params, forbidden_positions=[False, True]), revision=1)
        assert not blocked['calculation']['feasible']
        bond = client.run('process.fit_bond', json.loads((root/'examples/p5_bond_template.json').read_bytes()), revision=1)
        assert bond['calculation']['accepted'] and not bond.get('proposal_id')
    (evidence.parent/'frozen-results.json').write_text(json.dumps(
        {'settings': settings, 'legacy': legacy, 'tif': tif, 'blocked_tif': blocked, 'bond': bond,
         'gui_exit_code': code, 'project': str(project)}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('P5 frozen portable/v1 trace/compensate GUI/review/reopen/bond/OSQP TIF passed')
finally:
    if userdata.exists():
        assert userdata.resolve().parent == dist.resolve()
        userdata.rename(scratch/'portable-userdata')
    flag.unlink(missing_ok=True)
