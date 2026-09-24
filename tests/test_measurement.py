import numpy as np
import pytest

from axiraylab.compute.measurement import calibrated, covariance_matrix, estimate
from axiraylab.contracts import ArtifactRef
from axiraylab.measurement_contracts import StateEstimateCompute
from axiraylab.measurement_examples import (
    reference_compensation_system,
    reference_estimate,
    reference_measurement,
)

REF = ArtifactRef(hash='0'*64, size_bytes=1)


def fixture():
    system = reference_compensation_system()
    bundle = reference_measurement(system)
    req = reference_estimate(REF)
    return system, bundle, req


def test_calibration_units_covariance_and_missing_mask():
    _, bundle, _ = fixture()
    values, cov, obs = calibrated(bundle)
    assert np.allclose(values, [-100e-6, 50e-6], rtol=0, atol=1e-18)
    assert cov[0, 1] == pytest.approx(4e-15)
    missing = bundle.model_copy(update={'observations': (bundle.observations[0], bundle.observations[1].model_copy(update={'raw_value': None, 'valid': False}))})
    values, cov, obs = calibrated(missing)
    assert len(values) == 1 and cov.shape == (1, 1) and obs[0].id == 'X'
    for bad in (((1., 2.), (2., 1.)), ((1., 0.), (1., 1.)), ((0., 1.), (1., 1.))):
        with pytest.raises(ValueError, match='COVARIANCE'):
            covariance_matrix(bad)
    with pytest.raises(ValueError, match='PD'):
        covariance_matrix(((1., 1.), (1., 1.)), positive=True)


def test_real_estimate_matches_analytic_state_and_correlated_covariance():
    system, bundle, req = fixture()
    result = estimate(StateEstimateCompute(snapshot=system, measurement=bundle, request=req))
    assert result.gate == 'IDENTIFIED'
    assert result.state_values == pytest.approx((100e-6, -50e-6), abs=1e-12)
    assert np.allclose(result.jacobian_si, -np.eye(2), atol=1e-8)
    assert np.allclose(result.covariance_si, np.asarray(bundle.raw_covariance)*1e-12, rtol=1e-7, atol=1e-25)
    assert result.standard_deviations_si == pytest.approx((1e-7, 2e-7), rel=1e-7)
    assert not result.work_order_allowed


def test_source_drift_confounded_with_target_needs_measurement():
    system, bundle, req = fixture()
    nuisance = req.variables[0].model_copy(update={'id': 'SOURCE_X', 'frame_id': 'SOURCE_FRAME', 'role': 'NUISANCE'})
    req = req.model_copy(update={'variables': (*req.variables, nuisance)})
    result = estimate(StateEstimateCompute(snapshot=system, measurement=bundle, request=req))
    assert result.gate == 'NEEDS_MEASUREMENT'
    assert result.algebraic_rank < 3
    assert result.standard_deviations_si[0] is None
    assert result.standard_deviations_si[2] is None
    assert result.standard_deviations_si[1] is not None


def test_remeasurement_requires_same_datum_and_explicit_cross_noise():
    from axiraylab.compute.measurement import compare_measurements
    _, before, _ = fixture()
    after = before.model_copy(update={'id': 'AFTER', 'observations': (
        before.observations[0].model_copy(update={'raw_value': -90.}), before.observations[1])})
    comparison = compare_measurements(before, after)
    assert comparison['delta_si'] == pytest.approx([10e-6, 0.], abs=1e-18)
    assert comparison['covariance_si'] is None
    compared = compare_measurements(before, after, ((0., 0.), (0., 0.)))
    assert compared['standard_deviations_si'] == pytest.approx(np.sqrt(2)*np.array([1e-7, 2e-7]))
    with pytest.raises(ValueError, match='DATUM'):
        compare_measurements(before, after.model_copy(update={'physical_datum_id': 'OTHER'}))


def test_missing_axis_recommends_informative_measurement_and_stops_at_three_rounds():
    from axiraylab.measurement_contracts import MeasurementCandidate
    system, bundle, req = fixture()
    bundle = bundle.model_copy(update={'observations': (bundle.observations[0],
        bundle.observations[1].model_copy(update={'raw_value': None, 'valid': False}))})
    library = tuple(MeasurementCandidate(id=axis, channel_id='CH1550', frame_id='DET_FRAME',
        metric='centroid_'+axis.lower()+'_m', instrument_id='REFERENCE', expected_std_si=1e-7,
        duration_s=1. if axis == 'X' else 10.) for axis in ('X', 'Y'))
    req = req.model_copy(update={'measurement_library': library})
    result = estimate(StateEstimateCompute(snapshot=system, measurement=bundle, request=req))
    assert result.gate == 'NEEDS_MEASUREMENT'
    assert result.measurement_plans[0]['candidate']['id'] == 'Y'
    assert result.measurement_plans[0]['predicted_rank'] == 2
    assert result.measurement_plans[0]['motion_command'] is None
    result = estimate(StateEstimateCompute(snapshot=system, measurement=bundle,
        request=req.model_copy(update={'measurement_round': 3})))
    assert result.gate == 'NEEDS_MEASUREMENT' and not result.measurement_plans
