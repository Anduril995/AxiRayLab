"""限定单元件的参考动作；实测解释、实际动作和终态预测保持分开。"""
import itertools
import time

import numpy as np
from scipy.optimize import linprog
from scipy.spatial.transform import Rotation

from axiraylab.adapters.system_optics import patched_frame
from axiraylab.compute.design import Evaluator, apply_values
from axiraylab.compute.measurement import affected_elements, covariance_matrix, pose_variables
from axiraylab.compute.numerics import support_matrix
from axiraylab.compute.process import predict_bond
from axiraylab.contracts import canonical
from axiraylab.design_contracts import DesignOptimizationRequest, DesignVariable
from axiraylab.optical_contracts import FramePatch
from axiraylab.process_contracts import CompensateResult


def patch_pose(system, frame_id, pose):
    return patched_frame(system, FramePatch(frame_id=frame_id, translation_local_m=tuple(float(x) for x in pose[:3]),
                                            rotation_local_rad=tuple(float(x) for x in pose[3:])))


def inverse_pose(nominal, estimated, frame_id, drift):
    before = next(f for f in nominal.frames if f.id == frame_id)
    current = next(f for f in estimated.frames if f.id == frame_id)
    rb = Rotation.from_quat(before.quaternion_wxyz, scalar_first=True).as_matrix()
    re = Rotation.from_quat(current.quaternion_wxyz, scalar_first=True).as_matrix()
    qf = Rotation.from_rotvec(drift[3:]).as_matrix()
    qc = re.T@rb@qf.T
    c = np.asarray(current.pivot_local_m)
    dt = re.T@(np.asarray(before.translation_m)-current.translation_m)-c+qc@qf@c-qc@drift[:3]
    return np.r_[dt, Rotation.from_matrix(qc).as_rotvec()]


def support_candidates(action, target):
    s = support_matrix(action.support_xy_m)
    d = -np.linalg.solve(s, np.eye(3))
    indices = [2, 3, 4]
    # 每个活动集合单独求线性约束，最小有效去除不能在结果之后舍入。
    candidates = []
    for active in itertools.product((False, True), repeat=3):
        lower = np.where(active, action.minimum_removal_m, 0.)
        upper = np.where(active, action.maximum_removal_m, 0.)
        if np.any(lower > upper):
            continue
        pose_lo = np.maximum(np.asarray(action.pose_lower)[indices], target[indices]-np.asarray(action.pose_tolerance)[indices])
        pose_hi = np.minimum(np.asarray(action.pose_upper)[indices], target[indices]+np.asarray(action.pose_tolerance)[indices])
        if action.allow_axial_drop:
            pose_lo[0], pose_hi[0] = action.pose_lower[2], action.pose_upper[2]
        if np.any(pose_lo > pose_hi):
            continue
        scales = np.asarray([1e-7, 1e-5, 1e-5])
        response = d*1e-7/scales[:, None]
        result = linprog(np.ones(3), A_ub=np.vstack((response, -response)),
            b_ub=np.r_[pose_hi/scales, -pose_lo/scales], bounds=list(zip(lower/1e-7, upper/1e-7)), method='highs')
        if result.success:
            removal = result.x*1e-7
            q = d@removal
            pose = np.array([0., 0., q[0], q[1], q[2], 0.])
            candidates.append({'pose': pose, 'removal': removal, 'serials': (), 'covariance': np.zeros((6, 6))})
    return sorted(candidates, key=lambda c: float(c['removal'].sum()))


def shim_candidates(action, target):
    s = support_matrix(action.support_xy_m)
    candidates = []
    for choice in itertools.product(*action.shim_options):
        if len({item.serial_number for item in choice}) != 3:
            continue
        if any(not item.available or item.material_id != action.shim_material_id or item.area_m2 < action.minimum_shim_area_m2 or
               item.parallelism_rad > action.maximum_parallelism_rad for item in choice):
            continue
        delta = np.asarray([item.thickness_m for item in choice])-action.old_shim_thickness_m
        q = np.linalg.solve(s, delta)
        pose = np.array([0., 0., q[0], q[1], q[2], 0.])
        d = np.linalg.solve(s, np.eye(3))
        covariance = np.zeros((6, 6))
        covariance[np.ix_([2, 3, 4], [2, 3, 4])] = (d*np.asarray([item.standard_uncertainty_m**2 for item in choice]))@d.T
        candidates.append({'pose': pose, 'removal': None, 'serials': tuple(item.serial_number for item in choice),
                           'covariance': covariance})
    candidates.sort(key=lambda c: float(np.linalg.norm((c['pose']-target)/action.pose_tolerance)))
    return candidates[:20]


def covariance_samples(cov, count, rng):
    covariance_matrix(cov)
    diagonal = np.diag(cov)
    active = diagonal > 0
    output = np.zeros((count, len(cov)))
    if active.any():
        scale = np.sqrt(diagonal[active])
        correlation = cov[np.ix_(active, active)]/np.outer(scale, scale)
        eig, vectors = np.linalg.eigh(correlation)
        factor = scale[:, None]*vectors*np.sqrt(np.maximum(eig, 0.))
        half = rng.standard_normal(((count+1)//2, len(eig)))@factor.T
        output[:, active] = np.vstack((half, -half))[:count]
    return output


def compensate(compute, cancelled=None):
    base, estimate, req = compute.snapshot, compute.estimate, compute.request
    action = req.action
    result = {'base_snapshot': base.id, 'request': req.model_dump(mode='json'), 'feasible': False,
              'gate': 'NO_FEASIBLE_ACTION', 'candidate': None, 'pose_delta': None, 'uncertainty_seed': req.seed,
              'candidates_screened': 0,
              'diagnostics': ['仅指定元件动作；候选为预测快照，实际执行量保持未知',
                              '有限相关高斯参考场景，不代表统计置信或所有工况；过程与估计误差假定独立',
                              '未具备真实工艺资格；禁止制造工单、库存实物占用或机床执行']}
    def finish():
        return CompensateResult.model_validate_json(canonical(result))
    if estimate.base_snapshot != base.id:
        raise ValueError('E_ESTIMATE_STALE')
    if estimate.gate != 'IDENTIFIED' or any(x is None for row in estimate.covariance_si for x in row):
        result['gate'] = 'NEEDS_MEASUREMENT'
        return finish()
    if action.element_id != estimate.request.target_element_id or action.frame_id != estimate.request.target_frame_id or affected_elements(base, action.frame_id) != {action.element_id}:
        raise ValueError('E_COMPENSATE_TARGET')
    element = next(e for e in base.elements if e.id == action.element_id)
    allowed = {'RIGID_POSE_ADJUST': {'UNCOATED_LOOSE', 'COATED_LOOSE', 'DRY_ASSEMBLED'},
               'SUPPORT_REMOVAL': {'UNCOATED_LOOSE', 'COATED_LOOSE'}, 'SHIM_REPLACE': {'DRY_ASSEMBLED'},
               'BOND_PRESET': {'DRY_ASSEMBLED', 'WET_BOND'}}
    if element.state not in allowed[action.family] or 'REFERENCE_POSE' not in element.allowed_action_families:
        raise ValueError('E_ACTION_PHYSICAL_STATE_OR_PERMISSION')
    drift = np.zeros(6)
    process_covariance = covariance_matrix(action.process_covariance)
    if action.family == 'BOND_PRESET':
        if compute.bond_model is None or compute.bond_model.frame_id != action.frame_id:
            raise ValueError('E_BOND_MODEL_REQUIRED')
        drift, next_actual_cov, _ = predict_bond(compute.bond_model, req.bond_features, req.glue_id, req.batch_id, req.temperature_k)
        process_covariance += next_actual_cov
    elif req.bond_model_ref is not None:
        raise ValueError('E_BOND_ACTION_MISMATCH')
    target = inverse_pose(base, estimate.estimated_snapshot, action.frame_id, drift)
    if action.family == 'SUPPORT_REMOVAL':
        candidates = support_candidates(action, target)
    elif action.family == 'SHIM_REPLACE':
        candidates = shim_candidates(action, target)
    else:
        candidates = [{'pose': target, 'removal': None, 'serials': (), 'covariance': np.zeros((6, 6))}]
    channels = tuple(c.id for c in base.channels)
    # 光学评价复用P4相同指标和硬约束代码；零增量变量仅用于调用统一评价入口。
    analysis_request = DesignOptimizationRequest(base_snapshot=base.id,
        variables=(DesignVariable(id='EVAL_ZERO', object_id=action.frame_id, parameter_path='local_tx',
                                  unit='m', scale=1e-3, lower=-1e-3, upper=1e-3, initial=0.),),
        requirements=req.requirements, soft_objectives=req.soft_objectives, channel_ids=channels, analyses=req.analyses)
    if {r.channel_id for r in req.requirements.hard_constraints} != set(channels):
        raise ValueError('E_COMPENSATE_ALL_CHANNELS')
    evaluations, started = 0, time.monotonic()
    def evaluate(model, samples):
        nonlocal evaluations
        if cancelled and cancelled.is_set():
            raise ValueError('E_CANCELLED')
        if evaluations+len(channels) > req.max_evaluations or time.monotonic()-started > 60:
            raise ValueError('E_COMPENSATE_BUDGET')
        evaluator = Evaluator(model, analysis_request)
        value = evaluator.evaluate([0.], (), samples, req.max_evaluations)
        evaluations += evaluator.count
        return value
    result['before'] = evaluate(estimate.estimated_snapshot, 64)
    state_cov = covariance_matrix(estimate.covariance_si)
    state_draws = covariance_samples(state_cov, req.uncertainty_samples, np.random.default_rng(req.seed))
    variables = pose_variables(estimate.request.variables)
    for item in candidates:
        result['candidates_screened'] += 1
        pose = item['pose']
        delta = abs(pose-target)
        if action.allow_axial_drop:
            delta[2] = 0.
        # LP的舍入容差仅用于浮点边界，不能放宽请求中的机械余量。
        epsilon = 1e-14*np.maximum(np.asarray(action.pose_tolerance), 1e-12)
        if np.any(pose < np.asarray(action.pose_lower)-epsilon) or np.any(pose > np.asarray(action.pose_upper)+epsilon) or np.any(delta > np.asarray(action.pose_tolerance)*(1+1e-8)):
            continue
        candidate = patch_pose(estimate.estimated_snapshot, action.frame_id, pose)
        final = patch_pose(candidate, action.frame_id, drift) if action.family == 'BOND_PRESET' else candidate
        coarse = evaluate(final, 32)
        if not coarse['feasible']:
            continue
        after = evaluate(final, 64)
        if not after['feasible']:
            continue
        process_draws = covariance_samples(process_covariance+item['covariance'], req.uncertainty_samples,
                                           np.random.default_rng(req.seed+1))
        cases = []
        for state_delta, process_delta in zip(state_draws, process_draws):
            perturbed = apply_values(base, variables, np.asarray(estimate.state_values)+state_delta)
            applied = patch_pose(perturbed, action.frame_id, pose)
            if action.family == 'BOND_PRESET':
                applied = patch_pose(applied, action.frame_id, drift)
            applied = patch_pose(applied, action.frame_id, process_delta)
            cases.append(evaluate(applied, 64))
        margins = [after['worst_margin'], *[c['worst_margin'] for c in cases]]
        result.update(after=after, uncertainty_cases=cases, uncertainty_margins=margins,
                      worst_case_margin=min(margins), evaluations=evaluations)
        if min(margins) < 0:
            result['gate'] = 'UNCERTAINTY_EXCEEDS_BUDGET'
            continue
        result.update(feasible=True, gate='REFERENCE_REVIEW_READY', candidate=candidate.model_dump(mode='json'),
                      predicted_final=final.model_dump(mode='json'), pose_delta=pose.tolist(),
                      support_removal_m=item['removal'].tolist() if item['removal'] is not None else None,
                      shim_serials=item['serials'])
        break
    result['evaluations'] = evaluations
    if not candidates and action.family == 'SHIM_REPLACE':
        result['gate'] = 'E_SHIM_INFEASIBLE'
        result['diagnostics'].append('所需支撑高度增量：'+str((support_matrix(action.support_xy_m)@target[[2, 3, 4]]).tolist()))
    return finish()
