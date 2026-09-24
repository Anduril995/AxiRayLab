"""单微倾参考反演与支撑闭环；不产生实物加工资格。"""
import numpy as np
from scipy.optimize import least_squares

from axiraylab.adapters.optics import OptilandEngine
from axiraylab.contracts import CompensationResult, ComputeRequest, OpticalModelSnapshot, new_id

from .numerics import central_jacobian, observability, solve_support_compensation, support_matrix


def changed(model, **kwargs):
    # model_copy不验证更新，重新走严格生产合同。
    data = model.model_dump(mode='python')
    data.update(kwargs)
    return OpticalModelSnapshot.model_validate(data)


def solve(request: ComputeRequest) -> CompensationResult:
    model = request.snapshot
    reference = OpticalModelSnapshot()
    fixed = ('frame', 'normal_local', 'source_origin_m', 'source_direction', 'detector_point_m',
             'detector_normal', 'support_xy_m')
    if any(getattr(model, key) != getattr(reference, key) for key in fixed) or model.support_pose != (0., 0., 0.):
        raise ValueError('E_OUT_OF_DOMAIN: 状态估计限于已冻结的单beta、未修配参考夹具')
    engine = OptilandEngine()
    before = engine.trace(model)
    measured = np.array([m.value_si for m in before.metrics])
    sigma = np.array([1e-7, 1e-6])
    if request.measurement:
        m = request.measurement
        if m.snapshot_id != model.id or m.frame_id != 'WORLD' or m.origin != 'REFERENCE_EXAMPLE':
            raise ValueError('E_MEASUREMENT: 基础夹具仅接受同快照WORLD参考量测')
        measured, sigma = np.array(m.values), np.array(m.standard_deviations)

    def forward(x):
        trace = engine.trace(changed(model, beta_rad=float(x[0])))
        return np.array([m.value_si for m in trace.metrics])

    fit = least_squares(lambda x: (forward(x*1e-6)-measured)/sigma, [0.], bounds=(-100., 100.),
                        xtol=1e-12, ftol=1e-12, gtol=1e-12)
    beta = float(fit.x[0]*1e-6)
    j = central_jacobian(forward, [beta], [1e-7])
    j2 = central_jacobian(forward, [beta], [5e-8])
    if not np.allclose(j, j2, atol=1e-8, rtol=1e-6):
        raise ValueError('E_JACOBIAN: 步长收敛失败')
    ob = observability(j2, np.diag(sigma**2), [1e-6], [[1.]])
    std = float(1 / np.linalg.norm(j2[:, 0]/sigma))
    if not ob.decision_identifiable or not fit.success:
        raise ValueError('E_UNOBSERVABLE: 需要补测')
    s = support_matrix(model.support_xy_m)
    # 固定rx=0、目标ry=-beta；选择使全部支撑只下降的最大dz。
    ry = -beta
    dz = float(np.min(np.array(model.support_xy_m)[:, 0]*ry)) if request.allow_axial_drop else 0.
    target = np.array([dz, 0., ry])
    result = solve_support_compensation(model.support_xy_m, np.eye(3), [0., 0., 0.], target,
                                       [1e-10, 1e-8, 1e-8], [request.max_removal_m]*3)
    pose = np.linalg.solve(s, -result.removal_m)
    # 量测反演的状态单独版本化；修配作用于估计状态，不能继续作用于名义beta。
    estimated = changed(model, id=new_id('EST'), beta_rad=beta)
    candidate = changed(estimated, id=new_id('S'), support_pose=tuple(float(v) for v in pose))
    after = engine.trace(candidate)
    return CompensationResult(estimated_snapshot=estimated, estimate_beta_rad=beta, estimate_std_rad=std, observability_rank=ob.rank,
        solver_success=result.solver_success, feasible=result.feasible,
        removal_m=tuple(float(v) for v in result.removal_m), pose_delta=tuple(float(v) for v in pose),
        before=before, after=after, candidate=candidate,
        diagnostics=('轴向下降已显式参与前向追迹；光斑残差不能视作零',
                     '无完整质量阈值，光学assessment保持INCONCLUSIVE',
                     '仅参考几何可行性；不允许实物工单',
                     '同一单beta参考问题：其他初始自由度固定，不能证明三自由度实测可辨识'))


def execute(request: ComputeRequest):
    if request.operation == 'optics.trace':
        return OptilandEngine().trace(request.snapshot)
    return solve(request)
