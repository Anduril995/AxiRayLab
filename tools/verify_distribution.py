"""验证开发包文件、源码对应关系、ZIP完整性及本构建残留进程。"""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

import psutil

parser = argparse.ArgumentParser()
parser.add_argument('--dist', type=Path, required=True)
parser.add_argument('--archive', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
dist = args.dist.resolve()
count = 0
errors = []
expected_files = {dist.name+'/manifest.sha256'}
for line in (dist/'manifest.sha256').read_text(encoding='utf-8').splitlines():
    digest, name = line.split('  ', 1)
    path = (dist/name).resolve()
    expected_files.add(dist.name+'/'+name)
    count += 1
    if not path.is_relative_to(dist) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        errors.append('manifest: '+name)
with zipfile.ZipFile(args.archive) as archive:
    if {item.filename for item in archive.infolist() if not item.is_dir()} != expected_files:
        errors.append('zip: file inventory mismatch')
    if archive.read(dist.name+'/manifest.sha256') != (dist/'manifest.sha256').read_bytes():
        errors.append('zip: manifest mismatch')
    failed = archive.testzip()
    if failed:
        errors.append('zip: '+failed)
lock = json.loads((dist/'release-lock.json').read_text(encoding='utf-8'))
for name, digest in lock['source_sha256'].items():
    path = (root/name).resolve()
    if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        errors.append('source: '+name)
remaining = []
for process in psutil.process_iter(['pid', 'exe']):
    try:
        if process.info['exe'] and Path(process.info['exe']).resolve().is_relative_to(dist):
            remaining.append(process.info['pid'])
    except (OSError, psutil.Error):
        continue
result = {'files_checked': count, 'errors': errors, 'remaining_processes': remaining,
          'zip_sha256': hashlib.sha256(args.archive.read_bytes()).hexdigest(),
          'zip_size_bytes': args.archive.stat().st_size, 'profile': lock['profile'],
          'model_included': lock['model_included'], 'real_model_tested': lock['real_model_tested'],
          'clean_machine_tested': lock['clean_machine_tested']}
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(result, ensure_ascii=False))
raise SystemExit(1 if errors or remaining else 0)
