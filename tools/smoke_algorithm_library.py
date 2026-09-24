"""在独立数据目录验证冻结GUI算法选择、计算与重开。"""
import argparse
import json
import os
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--variant', default='algorithm-library')
args = parser.parse_args()
evidence = root/'docs/evidence'/args.variant
environment = dict(os.environ, AXIRAYLAB_DATA_DIR=str(evidence/'test-userdata'))
executable = root/'dist'/args.variant/'AxiRayLab/AxiRayLab.exe'
project = evidence/'frozen-project'
for mode in ('create', 'reopen'):
    directory = evidence/f'frozen-{mode}'
    result = subprocess.run([str(executable), 'gui', '--fringe-smoke' if mode == 'create' else '--fringe-reopen',
                             str(project), '--algorithm-smoke', '--evidence', str(directory)],
                            env=environment, timeout=150, creationflags=subprocess.CREATE_NO_WINDOW)
    record = json.loads((directory/'verification.json').read_text(encoding='utf-8'))
    if result.returncode or not record['ok']:
        raise SystemExit(str(record))
    print(mode, 'PASS', record['pipeline'])
