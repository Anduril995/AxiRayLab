"""通用光路作业输出受控暂存数组，协议中仅返回小型摘要与校验清单。"""
import hashlib
from pathlib import Path

import numpy as np

from axiraylab.adapters.system_optics import SystemEngine
from axiraylab.contracts import canonical
from axiraylab.optical_contracts import SystemWorkerResult


def execute_system(request):
    engine = SystemEngine()
    if request.operation == 'system.evaluate':
        summary, arrays = engine.evaluate(request.snapshot, request.analysis)
    else:
        summary, arrays, _ = engine.trace(request.snapshot, request.analysis.channel_id, request.analysis.samples)
    output = Path(request.output_directory)
    if not output.is_absolute() or not output.is_dir():
        raise ValueError('E_COMPUTE_OUTPUT')
    frame = summary['reference_frame_id']
    staged = []
    units = {'ray_positions_m': 'm', 'ray_directions': '1', 'opl_m': 'm', 'ray_power_w': 'W',
             'ray_valid': '1', 'pupil_field': 'sqrt(W)/m', 'opd_m': 'm', 'pupil_mask': '1',
             'far_field': 'sqrt(W)/rad', 'theta_rad': 'rad', 'received_field': 'sqrt(W)/m'}
    for name, array in arrays.items():
        value = np.asarray(array, dtype='<c16' if np.iscomplexobj(array) else '<f8')
        if not np.isfinite(value).all():
            raise ValueError('E_ARRAY_FINITE')
        filename = name+'.npy'
        path = output / filename
        with path.open('xb') as stream:
            np.save(stream, value, allow_pickle=False)
        staged.append({'name': name, 'filename': filename, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                       'shape': list(value.shape), 'dtype': value.dtype.str, 'unit': units[name],
                       'frame_id': 'WORLD' if name in ('ray_positions_m', 'ray_directions') else frame})
    return SystemWorkerResult.model_validate_json(canonical({'summary': summary, 'staged_arrays': staged})).model_dump(mode='json')
