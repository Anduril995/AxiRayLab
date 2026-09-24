"""P3冻结程序验收：便携设置、v1兼容及v2真实波动/审批/重开。"""
import json
import os
import subprocess
import uuid
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client

root = Path(__file__).resolve().parents[1]
dist = root / 'dist/phase3/AxiRayLab'
evidence = root / 'docs/evidence/phase3/gui'
evidence.mkdir(parents=True, exist_ok=True)
scratch = root / '.runtime' / ('P3 中文 ' + uuid.uuid4().hex)
scratch.mkdir(parents=True)
flag, userdata = dist/'portable.flag', dist/'userdata'
if flag.exists() or userdata.exists():
    raise SystemExit('P3验收仅用于无用户数据的独立构建')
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
        legacy = client.call('project.create', {'path': str(scratch/'legacy.olm')})
        assert legacy['project']['snapshot']['schema_version'] == '1.0'
        traced = client.run('optics.trace', revision=0)
        assert traced['calculation']['engine_version'].startswith('optiland-')
    project = scratch/'通用光路.olm'
    process = subprocess.Popen([str(dist/'AxiRayLab.exe'), 'gui', '--system-smoke', str(project),
                                '--evidence', str(evidence)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        code = process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert code == 0, f'GUI exit={code}'
    workflow = json.loads((evidence/'gui-workflow.json').read_text(encoding='utf-8'))
    assert workflow['analysis']['calculation']['wave']['mode_coupling'] > .999999
    assert (evidence/'gui.png').is_file()
    with Client() as client:
        context = client.call('project.open', {'path': str(project)})
        assert context['project']['active_revision'] == 1
        neutral = client.call('system.export')
        neutral['surfaces'][0]['power_transmission'] = .9
        source = scratch/'进口处方.json'
        source.write_text(json.dumps(neutral, ensure_ascii=False), encoding='utf-8')
        proposal = client.call('system.import', {'path': str(source)}, revision=1)
        approval = client.call('proposal.approve', {'proposal_id': proposal['id']}, revision=1)
        client.call('project.commit_patch', {'approval_id': approval['id']}, revision=1)
        final = client.run('system.evaluate', {'channel_id': 'CH1550'}, revision=2)['calculation']
        assert abs(final['wave']['coupled_power_w']-.9) < 1e-10
        client.call('project.save')
    (evidence.parent/'frozen-results.json').write_text(json.dumps(
        {'settings': settings, 'legacy': traced, 'imported_result': final, 'gui_exit_code': code,
         'project': str(project)}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('P3 frozen portable/v1 trace/v2 GUI wave/import review/save reopen passed')
finally:
    if userdata.exists():
        assert userdata.resolve().parent == dist.resolve()
        userdata.rename(scratch/'portable-userdata')
    flag.unlink(missing_ok=True)
