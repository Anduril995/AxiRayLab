"""把用户原图封装为 PNG/多尺寸 ICO 资源；保持原始构图和透明度。"""
import hashlib
import json
import shutil
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage


def main():
    root = Path(__file__).resolve().parents[1]
    source = root / 'AxiRay Lab LOGO.png'
    assets = root / 'src/axiraylab/assets'
    assets.mkdir(exist_ok=True)
    original = QImage(str(source))
    if original.isNull() or original.width() != original.height():
        raise ValueError('需要可读取的正方形LOGO原图')
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    entries, payloads = [], []
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        frame = original.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not frame.save(buffer, 'PNG'):
            raise RuntimeError('图标尺寸编码失败')
        data = bytes(buffer.data())
        entries.append(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)
    (assets / 'axiraylab.ico').write_bytes(struct.pack('<HHH', 0, 1, len(sizes)) + b''.join(entries + payloads))
    shutil.copyfile(source, assets / 'logo.png')
    manifest = {'source': source.name, 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
                'source_size': [original.width(), original.height()], 'alpha': original.hasAlphaChannel(),
                'ico_sizes': sizes, 'processing': '原图逐字节复制；ICO仅等比缩放封装，不裁剪、不重绘',
                'authorization': '用户指定作为本软件LOGO；未据此认定其他用途或第三方权利'}
    (assets / 'branding.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
