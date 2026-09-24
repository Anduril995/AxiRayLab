"""UI 发行冒烟：实际冻结程序运行参考闭环，保存截图和可追溯元数据。"""
import argparse
import hashlib
import json
import os
import subprocess
import uuid
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, default=root / 'dist/ui-refresh/AxiRayLab')
    parser.add_argument('--evidence', type=Path, default=root / 'docs/evidence/ui-refresh/frozen')
    args = parser.parse_args()
    dist, evidence = args.dist.resolve(), args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    scratch = root / '.runtime' / ('UI验证-' + uuid.uuid4().hex)
    scratch.mkdir(parents=True)
    env = dict(os.environ, AXIRAYLAB_DATA_DIR=str(scratch / 'userdata'), PYTHONUTF8='1')
    command = [str(dist / 'AxiRayLab.exe'), 'gui', '--integration-smoke', str(scratch / '参考项目.olm'),
               '--evidence', str(evidence)]
    with (evidence / 'process.log').open('w', encoding='utf-8') as log:
        result = subprocess.run(command, env=env, stdout=log, stderr=log, timeout=180,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0, result.returncode
    workflow = json.loads((evidence / 'gui-workflow.json').read_bytes())
    assert workflow['compensate']['calculation']['feasible']
    assert workflow['reopened']['project']['active_revision'] == 1
    assert workflow['knowledge']['hits'] and workflow['backup']['verified']
    for name in ('compensate.png', 'knowledge.png', 'gui.png'):
        assert (evidence / name).stat().st_size > 1000
    paths = list((root / 'src/axiraylab').rglob('*.py'))
    paths += [dist / name for name in ('AxiRayLab.exe', 'AxiRayService.exe', 'AxiRayCompute.exe')]
    report = {'passed': True, 'project': str(scratch / '参考项目.olm'),
              'reference_only': True, 'commercial_release': False,
              'checks': ['frozen GUI', 'real compensation', 'review and commit', 'reopen committed revision',
                         'knowledge retrieval', 'verified backup', 'screenshots'],
              'sha256': {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}}
    (evidence / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
