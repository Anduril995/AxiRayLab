"""为本机安装指定独立数据目录；仅写路径引用，不复制密钥或会话到发行目录。"""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dist', type=Path, required=True)
    parser.add_argument('--data', type=Path, required=True)
    args = parser.parse_args()
    directory = args.dist.resolve(strict=True)
    data = args.data.resolve(strict=True)
    if not (directory / 'AxiRayLab.exe').is_file() or not data.is_dir():
        raise SystemExit('程序或用户数据目录不存在')
    (directory / 'userdata.path').write_text(str(data), encoding='utf-8')
    print('Installation data directory configured')


if __name__ == '__main__':
    main()
