import json

import numpy as np
import pytest

from axiraylab.compute.design import apply_values, cvar, optimize, validate_design
from axiraylab.design_contracts import DesignCompute, DesignOptimizationRequest
from axiraylab.design_examples import reference_design
from axiraylab.system_examples import reference_system


def run_design(tmp_path, mutate=None, system=None):
    system = system or reference_system()
    data = reference_design(system).model_dump(mode='json')
    if mutate:
        mutate(data)
    request = DesignOptimizationRequest.model_validate_json(json.dumps(data))
    return optimize(DesignCompute(snapshot=system, design=request, output_directory=str(tmp_path)))


def test_design_feasibility_restoration_and_dense_validation(tmp_path):
    result = run_design(tmp_path)
    assert result['feasible'], result
    assert result['before']['feasible'] is False
    assert result['candidate_values'][0] == pytest.approx(-.0005, abs=2e-8)
    assert 1 <= len(result['candidates']) <= 3
    for candidate in result['candidates']:
        assert candidate['validation']['samples'] == 32
        for scenario in candidate['validation']['scenarios']:
            assert scenario['channels']['CH1550']['centroid_x_m'] == pytest.approx(
                -candidate['values'][0]-scenario['offsets'].get('DET_X', 0.), abs=1e-12)
    assert (tmp_path/'checkpoint.json').is_file()


def test_hard_constraint_cannot_be_bought_by_soft_objective(tmp_path):
    def change(data):
        data['soft_objectives'][0]['target'] = -.001
        data['soft_objectives'][0]['weight'] = 1e3
    result = run_design(tmp_path, change)
    if result['feasible']:
        best = next(c for c in result['candidates'] if c['values'] == result['candidate_values'])
        assert best['validation']['worst_margin'] >= 0
    else:
        assert result['candidate_values'] is None


def test_impossible_power_and_budget_do_not_propose(tmp_path):
    def impossible(data):
        data['requirements']['hard_constraints'][0]['limit'] = 1.1
        data['max_evaluations'] = 35
    result = run_design(tmp_path, impossible)
    assert not result['feasible']
    assert result['best_infeasible'] is not None
    assert result['evaluations'] <= 35
    assert result['candidate_values'] is None


def test_shared_channels_use_one_physical_variable(tmp_path):
    system = reference_system()
    second = system.channels[0].model_copy(update={'id': 'RX', 'wavelength_m': 1.545e-6})
    system = system.model_copy(update={'channels': (*system.channels, second)})
    result = run_design(tmp_path, system=system)
    assert result['feasible'], result
    assert len(result['diff']) == 1
    for item in result['candidates']:
        for scenario in item['validation']['scenarios']:
            assert scenario['channels']['CH1550'] == scenario['channels']['RX']


@pytest.mark.parametrize('change,match', [
    (lambda d: d['variables'][0].update(unit='rad'), 'UNIT'),
    (lambda d: d.update(validation_seed=d['seed']), 'INDEPENDENT'),
    (lambda d: d.update(validation_scenarios=d['scenario_set']), 'REUSES'),
    (lambda d: d['sampling_policy'].update(search_samples=32, validation_samples=32), 'VALIDATION_GRID'),
])
def test_contract_rejects_ambiguous_requests(change, match):
    data = reference_design(reference_system()).model_dump(mode='json')
    change(data)
    with pytest.raises(ValueError, match=match):
        DesignOptimizationRequest.model_validate_json(json.dumps(data))


def test_fixed_base_source_and_unapproved_pose_locked():
    system = reference_system()
    req = reference_design(system)
    for frame in ('BASE', 'SOURCE_FRAME'):
        bad = req.model_copy(update={'variables': (req.variables[0].model_copy(update={'object_id': frame}),)})
        with pytest.raises(ValueError, match='LOCKED'):
            validate_design(system, bad)
    elements = tuple(e.model_copy(update={'allowed_action_families': ()}) for e in system.elements)
    with pytest.raises(ValueError, match='PERMISSION'):
        validate_design(system.model_copy(update={'elements': elements}), req)


def test_cvar_fractional_probability_and_pose_composition():
    assert cvar([0., 1., 3.], .5) == pytest.approx(7/3)
    system = reference_system()
    variable = reference_design(system).variables[0]
    rx = variable.model_copy(update={'id': 'RX', 'parameter_path': 'local_rx', 'unit': 'rad'})
    ry = rx.model_copy(update={'id': 'RY', 'parameter_path': 'local_ry'})
    a = apply_values(system, (rx, ry), (.01, .02))
    b = apply_values(system, (ry, rx), (.02, .01))
    assert np.allclose(a.frames[-1].quaternion_wxyz, b.frames[-1].quaternion_wxyz, atol=1e-14)


def test_real_wave_coupling_objective(tmp_path):
    def wave(data):
        data['scenario_set'] = []
        data['validation_scenarios'] = []
        data['requirements']['hard_constraints'] = data['requirements']['hard_constraints'][:1]
        data['soft_objectives'][0].update(metric='mode_coupling', unit='1', target=1., scale=1.)
        data['analyses'] = [{'channel_id': 'CH1550', 'mode_offset_m': [.0005, 0.]}]
    result = run_design(tmp_path, wave)
    assert result['feasible'], result
    best = next(c for c in result['candidates'] if c['values'] == result['candidate_values'])
    before = result['before']['scenarios'][0]['channels']['CH1550']['mode_coupling']
    after = best['validation']['scenarios'][0]['channels']['CH1550']['mode_coupling']
    assert before == pytest.approx(np.exp(-.25), abs=1e-5)
    assert after > .999
    assert after == pytest.approx(np.exp(-((-best['values'][0]-.0005)/.001)**2), abs=1e-5)


def test_correlated_offsets_are_applied_together():
    from axiraylab.compute.design import Evaluator
    from axiraylab.design_contracts import DesignScenario
    from axiraylab.optical_contracts import SystemFrame
    system = reference_system()
    system = system.model_copy(update={
        'frames': (*system.frames, SystemFrame(id='DET_CHILD', parent_id='DET_FRAME')),
        'surfaces': (*system.surfaces[:-1], system.surfaces[-1].model_copy(update={'frame_id': 'DET_CHILD'}))})
    req = reference_design(system)
    second = req.variables[0].model_copy(update={'id': 'CHILD_X', 'object_id': 'DET_CHILD'})
    req = req.model_copy(update={'variables': (*req.variables, second)})
    validate_design(system, req)
    cases = (DesignScenario(id='COMMON', offsets={'DET_X': .0001, 'CHILD_X': .0001}),
             DesignScenario(id='OPPOSITE', offsets={'DET_X': .0001, 'CHILD_X': -.0001}))
    result = Evaluator(system, req).evaluate([0., 0.], cases, 32, 100)
    common, opposite = result['scenarios'][1:]
    assert common['channels']['CH1550']['centroid_x_m'] == pytest.approx(-.0002, abs=1e-12)
    assert opposite['channels']['CH1550']['centroid_x_m'] == pytest.approx(0., abs=1e-12)


def test_thick_lens_focus_matches_independent_paraxial_matrix(tmp_path):
    from pathlib import Path

    from axiraylab.optical_contracts import OpticalSystem
    system = OpticalSystem.model_validate_json(Path('examples/neutral_spherical_lens.json').read_bytes())
    def focus(data):
        data['variables'][0].update(id='DET_Z', parameter_path='local_tz', scale=.05, lower=-.09, upper=.01)
        data['scenario_set'] = []
        data['validation_scenarios'] = []
        data['requirements']['hard_constraints'] = data['requirements']['hard_constraints'][:1]
        data['soft_objectives'][0].update(metric='rms_radius_m', target=0., scale=.001)
    result = run_design(tmp_path, focus, system)
    assert result['feasible'], result
    # [高度, n*角度]独立近轴矩阵；从第二面到后焦点距离为-A/C。
    first = np.array([[1., 0.], [-5., 1.]])
    translation = np.array([[1., .005/1.5], [0., 1.]])
    second = np.array([[1., 0.], [-5., 1.]])
    matrix = second @ translation @ first
    expected_z = .055-matrix[0, 0]/matrix[1, 0]
    actual_z = .2+result['candidate_values'][0]
    assert actual_z == pytest.approx(expected_z, abs=1e-4)
    best = next(c for c in result['candidates'] if c['values'] == result['candidate_values'])
    assert best['validation']['scenarios'][0]['channels']['CH1550']['rms_radius_m'] < 1e-6


def test_cancel_keeps_completed_search_without_approvable_result(tmp_path, monkeypatch):
    import threading

    from axiraylab.adapters.system_optics import SystemEngine
    cancelled = threading.Event()
    original = SystemEngine.trace
    calls = 0
    def trace(self, *args, **kwargs):
        nonlocal calls
        result = original(self, *args, **kwargs)
        calls += 1
        if calls == 3:
            cancelled.set()
        return result
    monkeypatch.setattr(SystemEngine, 'trace', trace)
    system = reference_system()
    result = optimize(DesignCompute(snapshot=system, design=reference_design(system), output_directory=str(tmp_path)), cancelled)
    assert result['termination'] == 'CANCELLED'
    assert not result['feasible']
    assert result['candidate_values'] is None
    checkpoint = json.loads((tmp_path/'checkpoint.json').read_bytes())
    assert checkpoint['evaluations'] == 3
    assert checkpoint['best_infeasible'] is not None
