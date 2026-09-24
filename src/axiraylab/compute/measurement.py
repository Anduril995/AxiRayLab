"""经标定标量观测的联合估计；可辨识性只来自测量信息。"""
import time

import numpy as np
from scipy.linalg import solve_triangular
from scipy.optimize import least_squares

from axiraylab.adapters.system_optics import SystemEngine, frame_transforms
from axiraylab.compute.design import apply_values
from axiraylab.design_contracts import DesignVariable
from axiraylab.measurement_contracts import UNIT_FACTORS, StateEstimateResult


def covariance_matrix(value, positive=False):
    c = np.asarray(value, dtype=float)
    if c.ndim != 2 or c.shape[0] != c.shape[1] or not np.isfinite(c).all():
        raise ValueError('E_COVARIANCE_SHAPE')
    diagonal = np.diag(c)
    if np.any(diagonal < 0) or (positive and np.any(diagonal <= 0)):
        raise ValueError('E_COVARIANCE_POSITIVE')
    active = diagonal > 0
    if np.any(c[~active] != 0) or np.any(c[:, ~active] != 0):
        raise ValueError('E_COVARIANCE_ZERO_VARIANCE')
    scale = np.sqrt(diagonal[active])
    normalized = c[np.ix_(active, active)] / np.outer(scale, scale)
    if not np.allclose(normalized, normalized.T, rtol=1e-10, atol=1e-12):
        raise ValueError('E_COVARIANCE_SYMMETRY')
    if normalized.size and np.linalg.eigvalsh(normalized).min() < -1e-10:
        raise ValueError('E_COVARIANCE_PSD')
    if positive:
        try:
            np.linalg.cholesky(c)
        except np.linalg.LinAlgError as exc:
            raise ValueError('E_COVARIANCE_PD: 不自动增加抖动') from exc
    return c


def calibrated(bundle):
    calibrations = {c.id: c for c in bundle.calibrations}
    valid = np.asarray([o.valid for o in bundle.observations])
    gains = np.asarray([UNIT_FACTORS[calibrations[o.calibration_id].input_unit]*calibrations[o.calibration_id].gain
                        for o in bundle.observations])
    values = np.asarray([o.raw_value*gains[i]+calibrations[o.calibration_id].offset_si
                         for i, o in enumerate(bundle.observations) if o.valid])
    raw = covariance_matrix(bundle.raw_covariance)
    systematic = covariance_matrix(bundle.calibration_covariance_si)
    total = (raw*np.outer(gains, gains)+systematic)[np.ix_(valid, valid)]
    covariance_matrix(total, positive=True)
    return values, total, tuple(o for o in bundle.observations if o.valid)


def compare_measurements(before, after, cross_covariance=None):
    if before.physical_datum_id != after.physical_datum_id or before.condition_id != after.condition_id:
        raise ValueError('E_REMEASUREMENT_DATUM_OR_CONDITION')
    y0, c0, obs0 = calibrated(before)
    y1, c1, obs1 = calibrated(after)
    if [(o.id, o.channel_id, o.frame_id, o.metric) for o in obs0] != [(o.id, o.channel_id, o.frame_id, o.metric) for o in obs1]:
        raise ValueError('E_REMEASUREMENT_CONFIGURATION')
    covariance = None
    if cross_covariance is not None:
        cross = np.asarray(cross_covariance)
        if cross.shape != c0.shape:
            raise ValueError('E_REMEASUREMENT_COVARIANCE_SHAPE')
        covariance_matrix(np.block([[c0, cross], [cross.T, c1]]))
        covariance = covariance_matrix(c0+c1-cross-cross.T)
    return {'kind': 'REMEASUREMENT_COMPARISON', 'before_id': before.id, 'after_id': after.id,
            'physical_datum_id': before.physical_datum_id, 'delta_si': (y1-y0).tolist(),
            'covariance_si': covariance.tolist() if covariance is not None else None,
            'standard_deviations_si': np.sqrt(np.diag(covariance)).tolist() if covariance is not None else None,
            'assessment': 'INCONCLUSIVE', 'work_order_allowed': False,
            'diagnostics': ['未提供跨次相关噪声时不推断独立性或置信区间；差值不构成整机复测签核']}


def pose_variables(variables):
    return tuple(DesignVariable(id=v.id, object_id=v.frame_id, parameter_path=v.component, unit=v.unit,
        scale=v.scale, lower=v.lower, upper=v.upper, initial=0.) for v in variables)


def affected_elements(system, frame_id):
    parents = {f.id: f.parent_id for f in system.frames}
    surfaces = {s.id: s for s in system.surfaces}
    result = set()
    for element in system.elements:
        for sid in element.surface_ids:
            current = surfaces[sid].frame_id
            while current not in ('WORLD', frame_id):
                current = parents[current]
            if current == frame_id:
                result.add(element.id)
    return result


def validate_measurement(system, bundle):
    if bundle.snapshot_id != system.id:
        raise ValueError('E_MEASUREMENT_SNAPSHOT')
    frames = {s.id: s.frame_id for s in system.surfaces}
    detectors = {d.id: frames[d.surface_id] for d in system.detectors}
    channels = {c.id: detectors[c.detector_id] for c in system.channels}
    for obs in bundle.observations:
        if channels.get(obs.channel_id) != obs.frame_id:
            raise ValueError('E_MEASUREMENT_DETECTOR_FRAME: 当前仅接受探测器局部坐标标量')
    return calibrated(bundle)


def observation_values(system, observations, samples, engine=None):
    engine = engine or SystemEngine()
    result = {}
    for channel in dict.fromkeys(o.channel_id for o in observations):
        summary, arrays, _ = engine.trace(system, channel, samples)
        if summary['centroid_m'] is None or set(summary['ray_status_counts']) != {'VALID'}:
            raise ValueError('E_ESTIMATE_NONDIFFERENTIABLE: 截光或追迹失效，需修改测量构型')
        rotation, _ = frame_transforms(system)[summary['reference_frame_id']]
        direction = np.average(arrays['ray_directions'] @ rotation, axis=0, weights=arrays['ray_power_w'])
        if direction[2] <= 0:
            raise ValueError('E_OBSERVATION_DIRECTION_DOMAIN')
        result[channel] = {'centroid_x_m': summary['centroid_m'][0], 'centroid_y_m': summary['centroid_m'][1],
                           'angle_x_rad': float(np.arctan2(direction[0], direction[2])),
                           'angle_y_rad': float(np.arctan2(direction[1], direction[2]))}
    return np.asarray([result[o.channel_id][o.metric] for o in observations])


def information(a, scales):
    _, singular, vt = np.linalg.svd(a, full_matrices=True)
    cutoff = max(a.shape)*np.finfo(float).eps*(singular[0] if singular.size else 0.)
    rank = int(np.sum(singular > cutoff))
    null = vt[rank:].T
    identifiable = np.linalg.norm(null, axis=1) < 1e-8
    covariance = (vt[:rank].T / singular[:rank]**2) @ vt[:rank] if rank else np.zeros((len(scales), len(scales)))
    covariance *= np.outer(scales, scales)
    std = np.sqrt(np.maximum(np.diag(covariance), 0.))
    return rank, singular, null, identifiable, covariance, std


def estimate(compute, cancelled=None):
    system, bundle, req = compute.snapshot, compute.measurement, compute.request
    measured, covariance, observations = validate_measurement(system, bundle)
    frames = {f.id for f in system.frames}
    if any(v.frame_id not in frames for v in req.variables):
        raise ValueError('E_STATE_FRAME')
    if affected_elements(system, req.target_frame_id) != {req.target_element_id}:
        raise ValueError('E_STATE_TARGET_OWNERSHIP')
    target = next(e for e in system.elements if e.id == req.target_element_id)
    if target.state != bundle.assembly_state:
        raise ValueError('E_MEASUREMENT_ASSEMBLY_STATE')
    channels = {c.id: c for c in system.channels}
    detector_frames = {d.id: next(s.frame_id for s in system.surfaces if s.id == d.surface_id) for d in system.detectors}
    for candidate in req.measurement_library:
        if candidate.channel_id not in channels or detector_frames[channels[candidate.channel_id].detector_id] != candidate.frame_id:
            raise ValueError('E_MEASUREMENT_PLAN_FRAME')
    chol = np.linalg.cholesky(covariance)
    scales = np.asarray([v.scale for v in req.variables])
    low, high = np.asarray([v.lower for v in req.variables])/scales, np.asarray([v.upper for v in req.variables])/scales
    variables = pose_variables(req.variables)
    engine, started, count = SystemEngine(), time.monotonic(), 0
    def forward(z, obs=observations):
        nonlocal count
        count += len({o.channel_id for o in obs})
        if count > req.max_evaluations or time.monotonic()-started > 60:
            raise ValueError('E_ESTIMATE_BUDGET')
        if cancelled and cancelled.is_set():
            raise ValueError('E_CANCELLED')
        return observation_values(apply_values(system, variables, np.asarray(z)*scales), obs, req.samples, engine)
    def white(x):
        return solve_triangular(chol, x, lower=True)
    fit = least_squares(lambda z: white(forward(z)-measured), np.zeros(len(scales)), bounds=(low, high),
                        diff_step=.01, xtol=1e-11, ftol=1e-11, gtol=1e-11, max_nfev=100)
    estimates = []
    h = .01
    for step in (h, h/2, h*2):
        columns = []
        for i in range(len(scales)):
            delta = np.zeros(len(scales))
            delta[i] = step
            columns.append((forward(fit.x+delta)-forward(fit.x-delta))/(2*step))
        estimates.append(np.column_stack(columns))
    a = white(estimates[1])
    # 导数差乘批准状态区间，直接检查其对观测噪声单位的影响。
    errors = np.maximum(np.linalg.norm(white(estimates[0]-estimates[1]), axis=0),
                        np.linalg.norm(white(estimates[2]-estimates[1]), axis=0))*np.maximum(abs(low), abs(high))
    rank, singular, null, identified, cov, std = information(a, scales)
    target_indices = [i for i, v in enumerate(req.variables) if v.role == 'TARGET']
    gate = 'IDENTIFIED'
    if not all(identified[i] and std[i] <= req.variables[i].maximum_std for i in target_indices):
        gate = 'NEEDS_MEASUREMENT'
    if not fit.success:
        gate = 'NO_CONVERGENCE'
    if np.sqrt(np.mean(fit.fun**2)) > req.max_whitened_rms:
        gate = 'MODEL_MISMATCH'
    if np.any(np.minimum(fit.x-low, high-fit.x) < 1e-5):
        gate = 'BOUNDARY_FIT'
    if np.any(errors > req.derivative_error_budget_sigma):
        gate = 'JACOBIAN_UNSTABLE'
    plans = []
    if gate == 'NEEDS_MEASUREMENT' and req.measurement_round < 3:
        for candidate in req.measurement_library:
            columns = []
            for i in range(len(scales)):
                delta = np.zeros(len(scales))
                delta[i] = h/2
                columns.append(float((forward(fit.x+delta, (candidate,))-forward(fit.x-delta, (candidate,)))[0]/h))
            augmented = np.vstack((a, np.asarray(columns)/candidate.expected_std_si))
            new_rank, _, _, known, _, new_std = information(augmented, scales)
            known_targets = sum(bool(known[i]) for i in target_indices)
            plans.append({'candidate': candidate.model_dump(mode='json'), 'predicted_rank': new_rank,
                'identifiable_target_count': known_targets,
                'target_standard_deviations_si': [float(new_std[i]) if known[i] else None for i in target_indices],
                'human_authorization_required': True, 'motion_command': None,
                'stop_condition': '同基准复测后重估；最多3轮后仍不足转工程师审查',
                'assumption': '预计新增噪声与已有数据独立；实际导入必须提供完整协方差'})
        plans.sort(key=lambda p: (-p['identifiable_target_count'], -p['predicted_rank'], p['candidate']['duration_s']))
        plans = plans[:3]
    state = apply_values(system, variables, fit.x*scales)
    state = state.model_copy(update={'origin': 'SIMULATED' if bundle.origin == 'MEASURED' else 'REFERENCE_EXAMPLE'})
    return StateEstimateResult(base_snapshot=system.id, measurement_ref=req.measurement_ref, request=req,
        origin=bundle.origin, estimated_snapshot=state, state_values=tuple(float(v) for v in fit.x*scales),
        predicted_si=tuple(float(v) for v in forward(fit.x)), valid_observation_ids=tuple(o.id for o in observations),
        whitened_residual=tuple(float(v) for v in fit.fun), jacobian_si=tuple(tuple(float(x) for x in row) for row in estimates[1]/scales),
        derivative_errors_sigma=tuple(float(x) for x in errors), derivative_steps_si=tuple(float(x) for x in scales*h/2),
        singular_values=tuple(float(x) for x in singular), algebraic_rank=rank,
        nullspace_scaled=tuple(tuple(float(x) for x in row) for row in null),
        standard_deviations_si=tuple(float(std[i]) if identified[i] else None for i in range(len(scales))),
        covariance_si=tuple(tuple(float(cov[i, j]) if identified[i] and identified[j] else None for j in range(len(scales))) for i in range(len(scales))),
        gate=gate, measurement_plans=tuple(plans), evaluations=count,
        diagnostics=('估计状态为模型解释，不等同真实工件或唯一根因；未加入先验信息',
                     '未列入未知量的自由度固定在输入快照，未建模误差可能影响结论',
                     'nullspace方向方差未定义，保留null而不报告伪逆零方差',
                     '补测达到3轮仍不足时转工程师审查' if req.measurement_round >= 3 else '补测建议不控制仪器'))
