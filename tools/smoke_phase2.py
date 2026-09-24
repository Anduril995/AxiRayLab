"""在独立P2构建中验证冻结路径、设置重开及真实GUI计算闭环。"""
import json
import os
import subprocess
import uuid
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client

root = Path(__file__).resolve().parents[1]
dist = root / 'dist/phase2/AxiRayLab'
evidence = root / 'docs/evidence/phase2/gui'
evidence.mkdir(parents=True, exist_ok=True)
scratch = root / '.runtime' / ('P2 中文 ' + uuid.uuid4().hex)
scratch.mkdir(parents=True)
flag = dist / 'portable.flag'
userdata = dist / 'userdata'
if flag.exists() or userdata.exists():
    raise SystemExit('仅允许对尚无用户数据的独立P2构建运行验收')
os.environ.pop('AXIRAYLAB_DATA_DIR', None)
os.environ['LOCALAPPDATA'] = str(scratch / 'local')
os.environ['PYTHONUTF8'] = '1'


def frozen_command(role):
    name = {'service': 'AxiRayService.exe', 'compute': 'AxiRayCompute.exe'}[role]
    return [str(dist / name), role]


transport.command = frozen_command
baseline = {p.relative_to(dist).as_posix() for p in dist.rglob('*')}
with Client() as client:
    default = client.call('settings.get')
    assert default['paths']['source'] == 'LOCALAPPDATA'
    assert Path(default['paths']['root']) == scratch / 'local' / 'AxiRayLab'
assert baseline == {p.relative_to(dist).as_posix() for p in dist.rglob('*')}
flag.touch(exist_ok=False)
try:
    # 用确定的文件/目录冲突模拟真实不可写目标，不修改ACL或系统权限。
    userdata.write_text('readonly-target-fixture', encoding='utf-8')
    with Client() as client:
        fallback = client.call('settings.get')
        assert fallback['paths']['source'] == 'LOCALAPPDATA'
        assert fallback['paths']['warning']
    assert userdata.read_text(encoding='utf-8') == 'readonly-target-fixture'
    userdata.unlink()
    with Client() as client:
        portable = client.call('settings.get')
        assert portable['paths']['source'] == 'PORTABLE'
        assert Path(portable['paths']['root']) == userdata
        saved = client.call('settings.save', {'expected_revision': 0,
                            'project_directory': str(scratch), 'model_manifest': None})
    with Client() as reopened:
        assert reopened.call('settings.get') == saved
        assert reopened.call('runtime.status')['model']['loaded'] is False
    process = subprocess.Popen([str(dist / 'AxiRayLab.exe'), 'gui', '--smoke', str(scratch / '参考.olm'),
                                '--evidence', str(evidence)], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        code = process.wait(timeout=240)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    assert code == 0, f'GUI exit={code}'
    assert (evidence / 'gui-workflow.json').is_file()
    assert (evidence / 'gui.png').is_file()
    (evidence.parent / 'paths.json').write_text(json.dumps(
        {'default': default, 'fallback': fallback, 'portable': saved, 'scratch': str(scratch),
         'readonly_test': '实际文件/目录冲突；未更改Windows ACL', 'gui_exit_code': code},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print('Frozen default/fallback/portable/settings restart and GUI workflow passed')
finally:
    # 只移动本脚本创建的测试数据，保留证据并保持发行目录不含用户数据。
    if userdata.exists():
        assert userdata.resolve().parent == dist.resolve()
        userdata.rename(scratch / 'portable-userdata')
    flag.unlink(missing_ok=True)
