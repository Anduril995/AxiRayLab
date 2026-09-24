"""用户显式运行的真实API验收：冻结GUI对话、退出、重开并续聊。"""
import argparse
import json
import os
import subprocess
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, default=root / 'dist/online-api/AxiRayLab')
    parser.add_argument('--evidence', type=Path, default=root / 'docs/evidence/online-api/frozen-online')
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    reports = {}
    for name, flag in (('initial', '--online-smoke'), ('reopened', '--history-smoke')):
        target = evidence / name
        target.mkdir(exist_ok=True)
        with (target / 'process.log').open('w', encoding='utf-8') as log:
            process = subprocess.run([str(args.dist.resolve() / 'AxiRayLab.exe'), 'gui', flag, str(target)],
                                     stdout=log, stderr=log, timeout=180,
                                     env=dict(os.environ, PYTHONUTF8='1'),
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        report = json.loads((target / 'verification.json').read_bytes())
        assert process.returncode == 0 and report['passed'], report.get('error')
        assert (target / 'online-chat.png').is_file()
        reports[name] = report
    assert reports['initial']['session_id'] == reports['reopened']['session_id']
    assert reports['reopened']['restored_messages'] == 4
    assert len(reports['reopened']['messages']) == 6
    (evidence / 'verification.json').write_text(json.dumps({'passed': True, 'reports': reports},
                                               ensure_ascii=False, indent=2), encoding='utf-8')
    print('Frozen online conversation and restart passed')


if __name__ == '__main__':
    main()
