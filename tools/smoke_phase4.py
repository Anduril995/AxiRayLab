"""P4冻结程序：真实优化、审批、关闭重开与便携模式。"""
import json
import os
import subprocess
import uuid
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client

root = Path(__file__).resolve().parents[1]
dist = root/'dist/phase4/AxiRayLab'
evidence = root/'docs/evidence/phase4/gui'
evidence.mkdir(parents=True, exist_ok=True)
scratch = root/'.runtime'/('P4 中文 '+uuid.uuid4().hex)
scratch.mkdir(parents=True)
flag, userdata = dist/'portable.flag', dist/'userdata'
if flag.exists() or userdata.exists():
    raise SystemExit('P4验收要求独立构建目录无用户数据')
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
    project = scratch/'设计.olm'
    process = subprocess.Popen([str(dist/'AxiRayLab.exe'), 'gui', '--design-smoke', str(project),
                                '--evidence', str(evidence)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        code = process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert code == 0, f'GUI exit={code}'
    workflow = json.loads((evidence/'gui-workflow.json').read_text(encoding='utf-8'))
    assert workflow['design']['calculation']['feasible']
    assert workflow['reopened']['project']['active_revision'] == 1
    assert abs(workflow['trace']['calculation']['centroid_m'][0]-.0005) < 2e-8
    assert (evidence/'gui.png').is_file()
    with Client() as client:
        context = client.call('project.open', {'path': str(project)})
        assert context['project']['snapshot'] == workflow['reopened']['project']['snapshot']
        wave = client.run('system.evaluate', {'channel_id': 'CH1550', 'mode_offset_m': [.0005, 0.]}, revision=1)
        assert wave['calculation']['wave']['mode_coupling'] > .99999
        checkpoint = client.call('design.checkpoint', {'job_id': context['design_jobs'][0]})
        assert checkpoint['best_feasible']
    (evidence.parent/'frozen-results.json').write_text(json.dumps(
        {'settings': settings, 'legacy': legacy, 'wave': wave, 'gui_exit_code': code, 'project': str(project)},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print('P4 frozen portable/v1 trace/design GUI/review/reopen/Prysm/checkpoint passed')
finally:
    if userdata.exists():
        assert userdata.resolve().parent == dist.resolve()
        userdata.rename(scratch/'portable-userdata')
    flag.unlink(missing_ok=True)
