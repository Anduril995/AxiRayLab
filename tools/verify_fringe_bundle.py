"""核对冻结模块与当前源码、干涉闭环和发行数据隔离。"""
import argparse
import hashlib
import json
import types
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader


def signature(value):
    if isinstance(value, types.CodeType):
        return (value.co_code, value.co_names, value.co_varnames, value.co_freevars, value.co_cellvars,
                value.co_argcount, value.co_posonlyargcount, value.co_kwonlyargcount, value.co_flags,
                tuple(signature(c) for c in value.co_consts))
    if isinstance(value, tuple):
        return tuple(signature(c) for c in value)
    return value


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, default=Path('dist/interferometry/AxiRayLab'))
    parser.add_argument('--evidence', type=Path, default=Path('docs/evidence/interferometry'))
    args = parser.parse_args()
    checks, hashes = {}, {}
    for exe in ('AxiRayLab.exe', 'AxiRayService.exe', 'AxiRayCompute.exe'):
        path = args.dist/exe
        hashes[exe] = hashlib.sha256(path.read_bytes()).hexdigest()
        archive = CArchiveReader(str(path))
        embedded = archive.open_embedded_archive(next(n for n in archive.toc if n.endswith('.pyz')))
        for module in ('backend_contracts', 'backends', 'fringe_service', 'compute.fringe', 'compute.worker',
                       'gui_fringe', 'gui', 'gui_workbench', 'service', 'agent', 'cli', 'online',
                       'algorithm_contracts', 'algorithm_library', 'gui_algorithms', 'compute.algorithm_steps'):
            source = Path('src/axiraylab')/(module.replace('.', '/')+'.py')
            checks[exe+':'+module] = signature(embedded.extract('axiraylab.'+module)) == signature(
                compile(source.read_bytes(), str(source), 'exec'))
    created = json.loads((args.evidence/'frozen-create/verification.json').read_bytes())
    manifest = args.dist/'_internal/axiraylab/assets/algorithms.json'
    checks['algorithm_manifest'] = manifest.read_bytes() == Path('src/axiraylab/assets/algorithms.json').read_bytes()
    # 归档源码随发行保留，逐文件核对来源清单与本地副本。
    source_root = Path('src/axiraylab/assets/algorithm_sources')
    if source_root.exists():
        for source in source_root.rglob('*'):
            if source.is_file():
                relative = source.relative_to(source_root)
                target = args.dist/'_internal/axiraylab/assets/algorithm_sources'/relative
                checks['source:'+relative.as_posix()] = target.exists() and target.read_bytes() == source.read_bytes()
    reopened = json.loads((args.evidence/'frozen-reopen/verification.json').read_bytes())
    closed_loop = created['ok'] and reopened['ok'] and created['result_ref'] == reopened['result_ref']
    forbidden = [str(p.relative_to(args.dist)) for p in args.dist.rglob('*')
                 if p.name in ('online.json', 'chat_sessions', '.userdata', 'userdata')
                 or (p.name == 'settings.json' and p.parent == args.dist)]
    report = {'passed': all(checks.values()) and closed_loop and not forbidden,
              'module_checks': checks, 'sha256': hashes, 'closed_loop': closed_loop,
              'packaged_user_data': forbidden}
    (args.evidence/'bundle.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'module_count': len(checks), 'closed_loop': closed_loop}))
    raise SystemExit(0 if report['passed'] else 1)


if __name__ == '__main__':
    main()
