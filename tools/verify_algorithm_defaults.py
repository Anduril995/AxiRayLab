"""与上一版冻结计算模块独立对照，检查默认链数值兼容性。"""
import json
from pathlib import Path

import numpy as np
from PyInstaller.archive.readers import CArchiveReader

from axiraylab.backend_contracts import FringeSettings
from axiraylab.compute.fringe import example_image, read_image, reconstruct

archive = CArchiveReader('dist/interferometry/AxiRayLab/AxiRayCompute.exe')
embedded = archive.open_embedded_archive(next(name for name in archive.toc if name.endswith('.pyz')))
legacy = {'__name__': 'legacy_fringe'}
exec(embedded.extract('axiraylab.compute.fringe'), legacy)
image = read_image(example_image())
old, old_arrays = legacy['reconstruct'](image, FringeSettings())
new, new_arrays = reconstruct(image, FringeSettings())
checks = {name: bool(np.array_equal(array, new_arrays[name])) for name, array in old_arrays.items()}
checks['metrics'] = old['metrics'] == new['metrics']
result = {'passed': all(checks.values()), 'checks': checks, 'metrics': new['metrics']}
Path('docs/evidence/algorithm-library/default-compatibility.json').write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result['passed'] else 1)
