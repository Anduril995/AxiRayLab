"""从已验证的冻结程序生成干净便携包，不读取个人配置或凭据。"""
import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

from axiraylab.online import OnlineConfig


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--stage', type=Path, required=True)
    parser.add_argument('--archive', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source = root/'dist/algorithm-sources/AxiRayLab'
    stage = args.stage.resolve()
    # 只创建新目录；禁止覆盖现有交付或把本机userdata带入。
    if stage.exists() or args.archive.exists():
        raise SystemExit('暂存目录或目标ZIP已存在，请先确认新的输出路径')
    stage.mkdir(parents=True)
    for name in ('AxiRayLab.exe', 'AxiRayService.exe', 'AxiRayCompute.exe'):
        shutil.copy2(source/name, stage/name)
    for name in ('_internal', 'licenses'):
        shutil.copytree(source/name, stage/name)
    (stage/'portable.flag').touch()
    (stage/'userdata').mkdir()
    config = OnlineConfig(mode='ONLINE_API', model='kimi-k3', max_tokens=4096, timeout_s=120)
    (stage/'userdata/online.json').write_text(json.dumps(
        {'config': config.model_dump(mode='json'), 'credential': None}, ensure_ascii=False, indent=2), encoding='utf-8')
    shutil.copytree(root/'examples', stage/'examples', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    demo = stage/'examples/客户演示'
    demo.mkdir()
    for name in ('合成数据_五种像差与噪声.png', 'dataset.json', 'truth_opd_m.npy'):
        shutil.copy2(root/'docs/evidence/video-demo'/name, demo/name)
    shutil.copy2(root/'docs/PORTABLE_DEMO_GUIDE.txt', stage/'使用手册_README.txt')
    (stage/'项目').mkdir()
    (stage/'项目/在此保存演示项目.txt').write_text('新建项目时选择本目录中的新名称；项目本身也是文件夹，请完整保留。', encoding='utf-8-sig')
    schemas = stage/'schemas'
    schemas.mkdir()
    for name in ('ModelManifest', 'DatasetManifest', 'DatasetEntity', 'SourceAsset'):
        shutil.copy2(root/'schemas'/f'{name}.schema.json', schemas/f'{name}.schema.json')
    manifest = []
    for path in sorted(stage.rglob('*')):
        if path.is_file():
            manifest.append(hashlib.sha256(path.read_bytes()).hexdigest()+'  '+path.relative_to(stage).as_posix())
    (stage/'manifest.sha256').write_text('\n'.join(manifest)+'\n', encoding='utf-8')
    # ZIP根目录直接包含主程序，避免多层嵌套。
    with zipfile.ZipFile(args.archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                archive.write(path, path.relative_to(stage).as_posix())
    print(json.dumps({'archive': str(args.archive), 'files': len(manifest)+1,
                      'bytes': args.archive.stat().st_size}, ensure_ascii=False))


if __name__ == '__main__':
    main()
