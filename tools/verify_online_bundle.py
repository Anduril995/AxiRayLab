"""核对在线版冻结模块与源码、凭据排除及验收文件。"""
import argparse
import hashlib
import json
import types
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

from axiraylab.config import resolve_user_paths
from axiraylab.online import OnlineStore


def signature(value):
    if isinstance(value, types.CodeType):
        return (value.co_code, value.co_names, value.co_varnames, value.co_freevars, value.co_cellvars,
                value.co_argcount, value.co_posonlyargcount, value.co_kwonlyargcount, value.co_flags,
                tuple(signature(c) for c in value.co_consts))
    if isinstance(value, tuple):
        return tuple(signature(v) for v in value)
    return value


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, default=root / 'dist/online-api/AxiRayLab')
    parser.add_argument('--report', type=Path, default=root / 'docs/evidence/online-api/bundle.json')
    args = parser.parse_args()
    modules = ('gui', 'gui_model', 'gui_workbench', 'online', 'chat_history', 'agent', 'service', 'runtime', 'config')
    checks, hashes = {}, {}
    key = OnlineStore(resolve_user_paths()).key().encode()
    for name in ('AxiRayLab.exe', 'AxiRayService.exe', 'AxiRayCompute.exe'):
        path = args.dist / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        archive = CArchiveReader(str(path))
        embedded = archive.open_embedded_archive(next(n for n in archive.toc if n.endswith('.pyz')))
        for module in modules:
            source = root / 'src/axiraylab' / (module + '.py')
            expected = compile(source.read_bytes(), str(source), 'exec')
            actual = embedded.extract('axiraylab.' + module)
            checks[name + ':' + module] = signature(actual) == signature(expected)
    leaked = []
    for directory in ('src', 'tests', 'tools', 'docs'):
        for path in (root / directory).rglob('*'):
            if path.is_file() and path.suffix.lower() in ('.py', '.md', '.json', '.jsonl', '.log', '.xml', '.txt'):
                if key in path.read_bytes():
                    leaked.append(str(path.relative_to(root)))
    credential_files = [str(p.relative_to(args.dist)) for p in args.dist.rglob('online.json')]
    report = {'passed': all(checks.values()) and not leaked and not credential_files,
              'modules': checks, 'plaintext_key_files': leaked, 'packaged_credential_files': credential_files,
              'sha256': hashes}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'module_checks': len(checks), 'plaintext_key_files': leaked,
                      'packaged_credential_files': credential_files}, ensure_ascii=False))
    if not report['passed']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
