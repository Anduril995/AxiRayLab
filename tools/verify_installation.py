"""验证冻结Service在不同宿主环境下读取同一安装配置和会话目录。"""
import argparse
import json
import os
import subprocess
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, default=root / 'dist/online-api/AxiRayLab')
    parser.add_argument('--report', type=Path, default=root / 'docs/evidence/online-api/installation.json')
    args = parser.parse_args()
    commands = [{'protocol_version': '1.0', 'message_type': 'REQUEST', 'request_id': 'R-' + str(i),
                 'method': method, 'params': {}} for i, method in enumerate(
                    ('settings.get', 'online.get', 'chat.list', 'service.shutdown'))]
    payload = ''.join(json.dumps(row) + '\n' for row in commands).encode()
    reports = []
    for label in ('desktop', 'other-host'):
        env = dict(os.environ, PYTHONUTF8='1')
        env.pop('AXIRAYLAB_DATA_DIR', None)
        if label == 'other-host':
            env['LOCALAPPDATA'] = str(root / '.runtime/alternative-host')
        result = subprocess.run([str(args.dist.resolve() / 'AxiRayService.exe'), 'service'],
                                input=payload, capture_output=True, timeout=30, env=env,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        assert result.returncode == 0
        responses = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(responses) == 4 and all(row['status'] == 'OK' for row in responses)
        paths = responses[0]['result']['paths']
        assert paths['source'] == 'INSTALLATION'
        assert Path(paths['root']) == (root / '.userdata').resolve()
        assert responses[1]['result']['key_saved']
        assert responses[2]['result']['sessions']
        reports.append({'host': label, 'paths': paths, 'key_saved': True,
                        'history_count': len(responses[2]['result']['sessions'])})
    args.report.write_text(json.dumps({'passed': True, 'reports': reports}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Installation configuration and history paths verified')


if __name__ == '__main__':
    main()
