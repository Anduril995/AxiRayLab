import numpy as np
import pytest

from axiraylab.compute.compensate import compensate, shim_candidates, support_candidates
from axiraylab.compute.measurement import estimate
from axiraylab.compute.process import fit_bond, predict_bond, solve_tif
from axiraylab.contracts import ArtifactRef
from axiraylab.measurement_contracts import StateEstimateCompute
from axiraylab.measurement_examples import (
    reference_compensate,
    reference_compensation_system,
    reference_estimate,
    reference_measurement,
)
from axiraylab.process_contracts import (
    BondTrainingRequest,
    CompensateCompute,
    ReferenceAction,
    ShimItem,
    TifRequest,
)

REF = ArtifactRef(hash='0'*64, size_bytes=1)
XY = ((-.01, 0.), (.01, 0.), (0., .02))


def support_action(**updates):
    data = dict(family='SUPPORT_REMOVAL', element_id='E', frame_id='F', serial_number='PART',
                pose_lower=(0., 0., -1e-6, -1e-3, -1e-3, 0.), pose_upper=(0., 0., 0., 1e-3, 1e-3, 0.),
                pose_tolerance=(1e-12,)*6, support_xy_m=XY)
    data.update(updates)
    return ReferenceAction(**data)


def test_support_golden_sign_and_impossible_zero_axial():
    target = np.array([0., 0., -50e-9, -10e-6, 5e-6, 0.])
    candidates = support_candidates(support_action(), target)
    assert candidates
    assert candidates[0]['removal'] == pytest.approx([0., 100e-9, 250e-9], abs=2e-12)
    target[2] = 0.
    locked = support_action(pose_lower=(0., 0., 0., -1e-3, -1e-3, 0.))
    assert not support_candidates(locked, target)
    minimum = support_action(minimum_removal_m=(200e-9,)*3)
    target[2] = -50e-9
    assert not support_candidates(minimum, target)


def test_unique_shim_serial_and_real_discrete_heights():
    item = ShimItem(serial_number='ONLY_ONE', thickness_m=1e-3, standard_uncertainty_m=1e-9,
                    material_id='STEEL', area_m2=1e-4, parallelism_rad=1e-6, available=True)
    action = support_action(family='SHIM_REPLACE', shim_options=((item,), (item,), (item,)), shim_material_id='STEEL',
                            old_shim_thickness_m=(1e-3,)*3)
    assert shim_candidates(action, np.zeros(6)) == []
    items = tuple(item.model_copy(update={'serial_number': name, 'thickness_m': thickness}) for name, thickness in
                  (('A', 1e-3), ('B', 1e-3-100e-9), ('C', 1e-3-250e-9)))
    action = action.model_copy(update={'shim_options': tuple((x,) for x in items)})
    candidate = shim_candidates(action, np.zeros(6))[0]
    assert candidate['pose'][[2, 3, 4]] == pytest.approx([-50e-9, -10e-6, 5e-6], abs=1e-14)
    assert np.linalg.eigvalsh(candidate['covariance']).min() >= -1e-25


def bond_request():
    rng = np.random.default_rng(6)
    x = np.linspace(-1., 1., 24)
    direction = np.array([1., 2., 0., .1, -.2, .3])
    noise = rng.normal(0, 1e-8, len(x))[:, None]*direction
    changes = (2e-7+x[:, None]*1e-7)*np.ones((1, 6))+noise
    return BondTrainingRequest(model_id='BOND_REF', frame_id='DET_FRAME', glue_id='G', batch_id='B',
        temperature_range_k=(290., 300.), feature_names=('THICKNESS',), feature_units=('m',),
        features=tuple((float(v),) for v in x), changes_pose=tuple(tuple(float(v) for v in row) for row in changes),
        entity_ids=tuple('TRAIN_'+str(i) for i in range(len(x))), test_features=((-0.5,), (0.5,)),
        test_changes_pose=((1.5e-7,)*6, (2.5e-7,)*6), test_entity_ids=('TEST_A', 'TEST_B'),
        measurement_covariance=((0.,)*6,)*6, acceptance_tolerance=(2e-7,)*6)


def test_bond_holds_out_entities_and_retains_process_noise():
    request = bond_request()
    model = fit_bond(request)
    assert model.accepted
    mean, actual, measured = predict_bond(model, (0.,), 'G', 'B', 293.15)
    assert mean == pytest.approx([2e-7]*6, abs=2e-8)
    assert actual[0, 1] != 0
    latent = np.asarray(model.residual_covariance)/24
    assert actual[0, 0] > latent[0, 0]*10
    assert np.allclose(actual, measured)
    with pytest.raises(ValueError, match='DOMAIN'):
        predict_bond(model, (2.,), 'G', 'B', 293.15)
    with pytest.raises(ValueError, match='DOMAIN'):
        predict_bond(model, (0.,), 'G', 'WRONG', 293.15)


def test_tif_discrete_units_and_material_limits():
    request = TifRequest(surface_id='S', frame_id='F', absolute_reference_id='ABS', surface_state='UNCOATED_LOOSE',
        height_error_m=(2e-9, 6e-9), valid=(True, True), response_m_per_s=((1e-9, 0.), (0., 2e-9)),
        maximum_dwell_s=(10., 10.), forbidden_positions=(False, False), maximum_removal_m=(1e-8, 1e-8), residual_tolerance_m=1e-12)
    result = solve_tif(request)
    assert result.feasible
    assert result.dwell_s == pytest.approx((2., 3.), abs=1e-6)
    assert result.removal_m == pytest.approx(request.height_error_m, abs=1e-15)
    assert not result.work_order_allowed
    blocked = solve_tif(request.model_copy(update={'forbidden_positions': (False, True)}))
    assert not blocked.feasible and blocked.dwell_s[1] == 0
    limited = solve_tif(request.model_copy(update={'maximum_removal_m': (1e-9, 1e-9)}))
    assert not limited.feasible
    assert np.all(np.asarray(limited.removal_m) <= 1e-9*(1+1e-8))


def test_full_estimate_action_uncertainty_and_real_optical_validation():
    system = reference_compensation_system()
    estimated = estimate(StateEstimateCompute(snapshot=system, measurement=reference_measurement(system), request=reference_estimate(REF)))
    request = reference_compensate(REF)
    result = compensate(CompensateCompute(snapshot=system, estimate=estimated, request=request))
    assert result.feasible, result
    assert result.pose_delta[:2] == pytest.approx((-100e-6, 50e-6), abs=1e-12)
    assert result.after.samples == 64
    assert len(result.uncertainty_cases) == 16
    assert result.worst_case_margin >= 0
    before = result.before.scenarios[0].channels['CH1550']
    after = result.after.scenarios[0].channels['CH1550']
    assert before['centroid_x_m'] == pytest.approx(-100e-6, abs=1e-12)
    assert after['centroid_x_m'] == pytest.approx(0., abs=1e-12)
    noisy = request.action.model_copy(update={'process_covariance': tuple(tuple(1e-6 if i == j == 0 else 0. for j in range(6)) for i in range(6))})
    result = compensate(CompensateCompute(snapshot=system, estimate=estimated, request=request.model_copy(update={'action': noisy})))
    assert not result.feasible


def test_bond_preset_full_optics_and_gelled_state_blocked():
    system = reference_compensation_system()
    estimated = estimate(StateEstimateCompute(snapshot=system, measurement=reference_measurement(system), request=reference_estimate(REF)))
    request = reference_compensate(REF)
    action = request.action.model_copy(update={'family': 'BOND_PRESET', 'pose_lower': (-.001,)*6, 'pose_upper': (.001,)*6})
    request = request.model_copy(update={'action': action, 'bond_model_ref': REF, 'bond_features': (0.,), 'glue_id': 'G', 'batch_id': 'B'})
    model = fit_bond(bond_request())
    result = compensate(CompensateCompute(snapshot=system, estimate=estimated, request=request, bond_model=model))
    assert result.feasible, result
    assert result.candidate.frames[-1].translation_m != result.predicted_final.frames[-1].translation_m
    assert result.after.scenarios[0].channels['CH1550']['centroid_x_m'] == pytest.approx(0., abs=1e-12)
    gelled = system.model_copy(update={'elements': tuple(e.model_copy(update={'state': 'GELLED'}) if e.id == 'E_DET' else e for e in system.elements)})
    with pytest.raises(ValueError, match='PHYSICAL_STATE'):
        compensate(CompensateCompute(snapshot=gelled, estimate=estimated, request=request, bond_model=model))
