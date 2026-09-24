import numpy as np
import pytest

from axiraylab.adapters.optics import OptilandEngine
from axiraylab.compute.core import solve
from axiraylab.compute.numerics import (
    NumericalInputError,
    observability,
    solve_support_compensation,
    support_matrix,
    support_pose_from_removal,
    update_pose_local,
)
from axiraylab.contracts import ComputeRequest, Measurement, OpticalModelSnapshot


@pytest.mark.parametrize('beta', [-80e-6, -10e-6, 0., 10e-6, 80e-6])
def test_optiland_analytic(beta):
    r = OptilandEngine().trace(OpticalModelSnapshot(beta_rad=beta))
    np.testing.assert_allclose([m.value_si for m in r.metrics], [-.2*np.tan(2*beta), -2*beta], rtol=1e-9, atol=1e-14)


def test_independent_inverse_and_full_pose():
    model = OpticalModelSnapshot(beta_rad=12e-6)
    meas = Measurement(snapshot_id=model.id, values=(-.2*np.tan(24e-6), -24e-6))
    result = solve(ComputeRequest(operation='compensation.solve', snapshot=model, measurement=meas))
    assert result.estimate_beta_rad == pytest.approx(12e-6, abs=1e-12)
    assert result.feasible and not result.work_order_allowed
    np.testing.assert_allclose(result.removal_m, [240e-9, 0., 120e-9], atol=1e-12)
    # 局部下降经初始倾转进入世界坐标，不能丢弃平移项。
    # 平面方程-(x-tx)+(z-tz)=0；入射轴x=0的交点为tz-tx。
    expected_z = -120e-9*(np.cos(12e-6)-np.sin(12e-6))
    assert result.after.metrics[0].value_si == pytest.approx(expected_z, abs=1e-13)
    assert abs(result.after.metrics[1].value_si) < 1e-12
    assert result.after.metrics[0].assessment == 'INCONCLUSIVE'


def test_no_axial_drop_is_infeasible():
    result = solve(ComputeRequest(operation='compensation.solve', snapshot=OpticalModelSnapshot(), allow_axial_drop=False))
    assert result.solver_success and not result.feasible


def test_measurement_estimate_is_applied_to_candidate():
    model=OpticalModelSnapshot(beta_rad=10e-6)
    measurement=Measurement(snapshot_id=model.id,values=(-.2*np.tan(24e-6),-24e-6))
    result=solve(ComputeRequest(operation='compensation.solve',snapshot=model,measurement=measurement))
    assert result.estimated_snapshot.id != model.id
    assert result.candidate.beta_rad == pytest.approx(12e-6,abs=1e-12)
    assert abs(result.after.metrics[1].value_si)<1e-12


def test_original_support_golden_and_infeasible():
    xy = [[-.01, 0.], [.01, 0.], [0., .02]]
    np.testing.assert_allclose(support_pose_from_removal(xy, [0., 100e-9, 250e-9]), [-50e-9,-10e-6,5e-6], atol=1e-20)
    r = solve_support_compensation(xy, np.eye(3), [0.,0.,0.], [0.,-10e-6,5e-6], [1e-10,1e-8,1e-8], [1e-6]*3)
    assert r.solver_success and not r.feasible


def test_condition_rank_and_pivot():
    with pytest.raises(NumericalInputError):
        support_matrix([[-.01,0.],[.01,0.],[0.,1e-12]])
    j = np.array([[1.,0.,1.,0.],[0.,1.,0.,1.]])
    r = observability(j, np.eye(2), np.ones(4), np.eye(4))
    assert r.rank == 2 and not r.decision_identifiable
    rotation, translation = update_pose_local(np.eye(3), [0.,0.,0.], [0.,.01,0.], [0.,0.,0.], [.01,.02,.03])
    np.testing.assert_allclose(rotation @ [.01,.02,.03]+translation, [.01,.02,.03], atol=1e-14)
