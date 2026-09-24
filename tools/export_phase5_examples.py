"""导出显式合成参考；资源占位符必须由当前项目的真实引用替换。"""
from pathlib import Path

import numpy as np

from axiraylab.contracts import ArtifactRef
from axiraylab.measurement_examples import (
    reference_compensate,
    reference_compensation_system,
    reference_estimate,
    reference_measurement,
)
from axiraylab.process_contracts import BondTrainingRequest, TifRequest

root = Path(__file__).resolve().parents[1]
output = root/'examples'
system = reference_compensation_system().model_copy(update={'id': 'P5_REFERENCE_TEMPLATE'})
placeholder = ArtifactRef(hash='0'*64, size_bytes=1)
rng = np.random.default_rng(6)
x = np.linspace(-1., 1., 24)
noise = rng.normal(0., 1e-8, len(x))[:, None]*np.array([1., 2., 0., .1, -.2, .3])
y = (2e-7+x[:, None]*1e-7)*np.ones((1, 6))+noise
bond = BondTrainingRequest(model_id='BOND_REF', frame_id='DET_FRAME', glue_id='G', batch_id='B',
    temperature_range_k=(290., 300.), feature_names=('REFERENCE_COVARIATE',), feature_units=('1',),
    features=tuple((float(v),) for v in x), changes_pose=tuple(tuple(float(v) for v in row) for row in y),
    entity_ids=tuple('TRAIN_'+str(i) for i in range(len(x))), test_features=((-0.5,), (0.5,)),
    test_changes_pose=((1.5e-7,)*6, (2.5e-7,)*6), test_entity_ids=('TEST_A', 'TEST_B'),
    measurement_covariance=((0.,)*6,)*6, acceptance_tolerance=(2e-7,)*6)
tif = TifRequest(surface_id='AP1', frame_id='AP1_FRAME', absolute_reference_id='REFERENCE_ABS',
    surface_state='UNCOATED_LOOSE', height_error_m=(2e-9, 6e-9), valid=(True, True),
    response_m_per_s=((1e-9, 0.), (0., 2e-9)), maximum_dwell_s=(10., 10.),
    forbidden_positions=(False, False), maximum_removal_m=(1e-8, 1e-8), residual_tolerance_m=1e-12)
for name, value in {'measurement': reference_measurement(system), 'estimate': reference_estimate(placeholder),
                    'compensate': reference_compensate(placeholder), 'bond': bond, 'tif': tif}.items():
    (output/('p5_'+name+'_template.json')).write_text(value.model_dump_json(indent=2)+'\n', encoding='utf-8')
print('5 explicit reference templates exported')
