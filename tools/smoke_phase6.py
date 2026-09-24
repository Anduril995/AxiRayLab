"""P6冻结验收：无模型、知识权限、中英文检索、原数值链及备份恢复。"""
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client

root = Path(__file__).resolve().parents[1]
dist = root/'dist/phase6/AxiRayLab'
evidence = root/'docs/evidence/phase6/gui'
evidence.mkdir(parents=True, exist_ok=True)
scratch = root/'.runtime'/('P6 中文 '+uuid.uuid4().hex)
scratch.mkdir(parents=True)
flag, userdata = dist/'portable.flag', dist/'userdata'
if flag.exists() or userdata.exists():
    raise SystemExit('P6验收要求发行目录无用户数据')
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
        capabilities = client.call('application.capabilities')
        assert capabilities['model']['state'] == 'MODEL_MISSING'
        client.call('project.create', {'path': str(scratch/'legacy-v1')})
        legacy = client.run('optics.trace', revision=0)
        assert legacy['calculation']['engine_version'].startswith('optiland-')
        # 使用上一阶段已关闭验收项目的副本；不修改旧项目和历史证据。
        previous = Path(json.loads((root/'docs/evidence/phase5/frozen-results.json').read_bytes())['project'])
        shutil.copytree(previous, scratch/'phase5-copy')
        old = client.call('project.open', {'path': str(scratch/'phase5-copy')})
        assert old['project']['active_revision'] == 1 and old['measurements']
        old_trace = client.run('system.trace', {'channel_id': 'CH1550', 'samples': 64}, revision=1)
        assert max(abs(x) for x in old_trace['calculation']['centroid_m']) < 1e-12
    project = scratch/'集成参考.olm'
    process = subprocess.Popen([str(dist/'AxiRayLab.exe'), 'gui', '--integration-smoke', str(project),
        '--evidence', str(evidence)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        code = process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert code == 0, f'GUI exit={code}'
    workflow = json.loads((evidence/'gui-workflow.json').read_bytes())
    assert workflow['backup']['verified'] and workflow['knowledge']['hits']
    assert workflow['compensate']['calculation']['feasible']
    assert workflow['reopened']['project']['active_revision'] == 1
    assert all((evidence/name).is_file() for name in ('gui.png', 'compensate.png', 'knowledge.png'))
    with Client() as client:
        reopened = client.call('project.open', {'path': workflow['backup']['path']})
        assert reopened['project'] == workflow['reopened']['project']
        for query in ('支撑去除', 'system.trace'):
            assert client.call('knowledge.search', {'query': query})['hits']
        # 来源缺失的资源摘要必须保留未知，不能自动标成合成或实测。
        described = client.call('result.describe', {'ref': workflow['source_asset']['document_ref']})
        assert described['rows'][0]['value'] == '摘要未提供；请查看原始记录'
        wave = client.run('system.evaluate', {'channel_id': 'CH1550'}, revision=1)
        assert wave['calculation']['wave']['mode_coupling'] > .99999
        tif = client.run('process.solve_tif', json.loads((root/'examples/p5_tif_template.json').read_bytes()), revision=1)
        assert tif['calculation']['feasible'] and not tif.get('proposal_id')
        asset = workflow['source_asset']
        client.call('knowledge.review', {'asset_id': asset['asset_id'], 'expected_asset_revision': asset['revision'],
            'decision': 'REVOKED', 'license_expression': 'PROJECT_REFERENCE', 'license_text': '自有测试资料',
            'review_notes': '验收撤销权限', 'allowed_uses': []}, revision=1)
        assert not client.call('knowledge.search', {'query': '支撑去除'})['hits']
        client.call('project.save')
    (evidence.parent/'frozen-results.json').write_text(json.dumps(
        {'settings': settings, 'capabilities': capabilities, 'legacy': legacy, 'old_trace': old_trace,
         'wave': wave, 'tif': tif, 'gui_exit_code': code, 'project': str(project), 'backup': workflow['backup']},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print('P6 frozen portable/model-missing/v1/P5-compatibility/compensate/knowledge/revoke/backup/Prysm/OSQP passed')
finally:
    if userdata.exists():
        assert userdata.resolve().parent == dist.resolve()
        userdata.rename(scratch/'portable-userdata')
    flag.unlink(missing_ok=True)
