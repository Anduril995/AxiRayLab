"""从最终ZIP解压验证便携路径、真实计算和Qt窗口闭环，证据写在包外。"""
import argparse
import hashlib
import json
import os
import subprocess
import zipfile
from pathlib import Path

from axiraylab import transport
from axiraylab.client import Client


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--extract', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args()
    dist = args.extract.resolve()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    if dist.exists():
        raise SystemExit('验收解压目录须为新目录')
    with zipfile.ZipFile(args.archive) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert 'AxiRayLab.exe' in names and '使用手册_README.txt' in names
        assert not any(Path(name).name in {'userdata.path', 'HANDOFF.md', 'TASKS.md'} for name in names)
        assert [n for n in names if n.startswith('userdata/')] == ['userdata/online.json']
        archive.extractall(dist)
    manifest = (dist/'manifest.sha256').read_text(encoding='utf-8').splitlines()
    for line in manifest:
        digest, name = line.split('  ', 1)
        assert hashlib.sha256((dist/name).read_bytes()).hexdigest() == digest, name
    # 清除开发路径影响；应用须自行在解压目录解析便携标记。
    for key in ('AXIRAYLAB_DATA_DIR', 'PYTHONPATH', 'PYTHONHOME'):
        os.environ.pop(key, None)
    os.environ['PATH'] = os.pathsep.join([os.environ['SystemRoot'], str(Path(os.environ['SystemRoot'])/'System32')])
    os.environ['PYTHONUTF8'] = '1'
    transport.command = lambda role: [str(dist/('AxiRayService.exe' if role == 'service' else 'AxiRayCompute.exe')), role]
    with Client() as client:
        paths = client.call('settings.get')['paths']
        assert paths['source'] == 'PORTABLE', paths
        online = client.call('online.get')
        assert online['config']['model'] == 'kimi-k3' and not online['key_saved']
        assert len(client.call('algorithm.list')['algorithms']) == 14
        project = dist/'项目/复杂图片验证.olm'
        client.call('project.create', {'path': str(project)})
        imported = client.call('fringe.import', {'path': str(dist/'examples/客户演示/合成数据_五种像差与噪声.png')})
        job = client.call('fringe.solve', {'image_ref': imported['image_ref'], 'settings': {}}, 0)
        completed = client.wait_job(job['job_id'])
        assert completed['state'] == 'SUCCEEDED', completed
        result_ref = completed['result']
        view = client.call('fringe.view', {'result_ref': result_ref})
        metrics = view['calculation']['metrics']
        assert abs(metrics['pv_m'] * 1e9 - 275.634654570481) < .001
        assert abs(metrics['rms_m'] * 1e9 - 58.46239518111673) < .001
        client.call('project.save')
    with Client() as client:
        client.call('project.open', {'path': str(project)})
        assert client.call('fringe.view', {'result_ref': result_ref}) == view
    (evidence/'complex-result.json').write_text(json.dumps(view['calculation'], ensure_ascii=False, indent=2), encoding='utf-8')
    project = dist/'项目/窗口验证.olm'
    for mode in ('create', 'reopen'):
        folder = evidence/f'frozen-{mode}'
        process = subprocess.run([str(dist/'AxiRayLab.exe'), 'gui',
                                  '--fringe-smoke' if mode == 'create' else '--fringe-reopen', str(project),
                                  '--algorithm-smoke', '--evidence', str(folder)],
                                 timeout=150, creationflags=subprocess.CREATE_NO_WINDOW)
        assert process.returncode == 0
        assert json.loads((folder/'verification.json').read_text(encoding='utf-8'))['ok']
    process = subprocess.run([str(dist/'AxiRayLab.exe'), 'gui', '--integration-smoke',
                              str(dist/'项目/光路修配验证.olm'), '--evidence', str(evidence/'integration')],
                             timeout=240, creationflags=subprocess.CREATE_NO_WINDOW)
    assert process.returncode == 0
    record = {'passed': True, 'archive': str(args.archive.resolve()),
              'sha256': hashlib.sha256(args.archive.read_bytes()).hexdigest(),
              'manifest_files': len(manifest), 'portable_paths': paths,
              'api_preset_without_key': True, 'complex_fringe_save_reopen': True,
              'gui_compute_save_reopen': True, 'integration_exit_code': process.returncode,
              'clean_machine_tested': False, 'new_online_call': False}
    (evidence/'verification.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(record, ensure_ascii=False))


if __name__ == '__main__':
    main()
