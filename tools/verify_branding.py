"""核对用户原图、发行资源和 Windows EXE 内嵌图标，不依赖资源管理器缓存。"""
import hashlib
import json
import struct
from pathlib import Path

import pefile


def main():
    root = Path(__file__).resolve().parents[1]
    assets = root / 'src/axiraylab/assets'
    dist = root / 'dist/ui-branding/AxiRayLab'
    def digest(data):
        return hashlib.sha256(data).hexdigest()
    manifest = json.loads((assets / 'branding.json').read_bytes())
    original = (root / manifest['source']).read_bytes()
    assert digest(original) == manifest['source_sha256']
    assert original == (assets / 'logo.png').read_bytes()
    for name in ('logo.png', 'axiraylab.ico', 'branding.json'):
        assert (dist / '_internal/axiraylab/assets' / name).read_bytes() == (assets / name).read_bytes()
    ico = (assets / 'axiraylab.ico').read_bytes()
    reserved, kind, count = struct.unpack_from('<HHH', ico)
    assert (reserved, kind, count) == (0, 1, len(manifest['ico_sizes']))
    frames = []
    for index in range(count):
        width, height, _, _, _, _, length, offset = struct.unpack_from('<BBBBHHII', ico, 6 + index * 16)
        assert (width or 256) == (height or 256) == manifest['ico_sizes'][index]
        frames.append(digest(ico[offset:offset + length]))
    with pefile.PE(str(dist / 'AxiRayLab.exe')) as pe:
        resources = {entry.id: entry for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
        assert 14 in resources  # RT_GROUP_ICON
        embedded = []
        for entry in resources[3].directory.entries:  # RT_ICON
            for language in entry.directory.entries:
                data = language.data.struct
                embedded.append(digest(pe.get_data(data.OffsetToData, data.Size)))
    assert set(frames) == set(embedded)
    result = {'passed': True, 'original_unchanged': True, 'packaged_assets_identical': True,
              'embedded_icon_sizes': manifest['ico_sizes'], 'source_sha256': manifest['source_sha256'],
              'exe_sha256': digest((dist / 'AxiRayLab.exe').read_bytes()),
              'windows_shell_cache_and_pinned_shortcuts': '未验证；未修改系统图标缓存或用户快捷方式'}
    (root / 'docs/evidence/branding/icons.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
