"""真实光学的有限场景约束优化；软目标不能覆盖硬约束。"""
import time
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

from axiraylab.adapters.system_optics import SystemEngine, frame_transforms, patched_frame
from axiraylab.contracts import canonical, content_hash
from axiraylab.optical_contracts import FramePatch, OpticalSystem, SystemAnalysis


def validate_design(system, request):
    if system.id != request.base_snapshot:
        raise ValueError('E_DESIGN_SNAPSHOT')
    if set(request.channel_ids) != {c.id for c in system.channels}:
        raise ValueError('E_DESIGN_ALL_CHANNELS_REQUIRED')
    frames = {f.id: f for f in system.frames}
    surfaces = {s.id: s for s in system.surfaces}
    locked = set()
    for obj in (*system.sources, *system.assemblies):
        current = obj.frame_id
        while current != 'WORLD':
            locked.add(current)
            current = frames[current].parent_id
    for v in request.variables:
        if v.parameter_path.startswith('local_'):
            if v.object_id not in frames or v.object_id in locked:
                raise ValueError('E_DESIGN_FRAME_LOCKED')
            affected = []
            for element in system.elements:
                for sid in element.surface_ids:
                    current = surfaces[sid].frame_id
                    while current != 'WORLD' and current != v.object_id:
                        current = frames[current].parent_id
                    if current == v.object_id:
                        affected.append(element)
            if not affected or any('REFERENCE_POSE' not in e.allowed_action_families for e in affected):
                raise ValueError('E_DESIGN_POSE_PERMISSION')
        else:
            surface = surfaces.get(v.object_id)
            if surface is None or any('REFERENCE_PRESCRIPTION' not in e.allowed_action_families
                                      for e in system.elements if v.object_id in e.surface_ids):
                raise ValueError('E_DESIGN_PRESCRIPTION_PERMISSION')
            if v.parameter_path == 'curvature_per_m' and surface.geometry not in ('SPHERE', 'CONIC', 'EVEN_ASPHERE'):
                raise ValueError('E_DESIGN_GEOMETRY')
            if v.parameter_path == 'conic' and surface.geometry not in ('CONIC', 'EVEN_ASPHERE'):
                raise ValueError('E_DESIGN_GEOMETRY')
            if not v.lower <= getattr(surface, v.parameter_path) <= v.upper:
                raise ValueError('E_DESIGN_BASELINE_BOUND')
            if v.parameter_path == 'aperture_radius_m' and v.lower <= 0:
                raise ValueError('E_DESIGN_APERTURE_BOUND')
    for rule in request.requirements.frame_separations:
        if rule.first_frame not in frames or rule.second_frame not in frames or rule.first_frame == rule.second_frame:
            raise ValueError('E_DESIGN_SEPARATION_FRAME')
    groups = {}
    for v in request.variables:
        if v.coupling_group:
            key = (v.unit, v.scale, v.lower/v.scale, v.upper/v.scale, v.initial/v.scale)
            if v.coupling_group in groups and groups[v.coupling_group] != key:
                raise ValueError('E_DESIGN_COUPLING_GROUP: 组内须同单位、尺度和归一化边界/初值')
            groups[v.coupling_group] = key


def apply_values(system, variables, values):
    """每帧的三个旋转分量一次合成，避免顺序旋转导致不同物理定义。"""
    data = system.model_dump(mode='python')
    poses = {}
    for v, value in zip(variables, values):
        if v.parameter_path.startswith('local_'):
            translation, rotation = poses.setdefault(v.object_id, ([0., 0., 0.], [0., 0., 0.]))
            target = translation if v.parameter_path[6] == 't' else rotation
            target['xyz'.index(v.parameter_path[-1])] = float(value)
        else:
            for surface in data['surfaces']:
                if surface['id'] == v.object_id:
                    surface[v.parameter_path] = float(value)
    result = OpticalSystem.model_validate(data)
    for frame_id, (translation, rotation) in poses.items():
        if np.linalg.norm(rotation) > .05:
            raise ValueError('E_DESIGN_ROTATION_DOMAIN')
        result = patched_frame(result, FramePatch(frame_id=frame_id, translation_local_m=tuple(translation),
                                                 rotation_local_rad=tuple(rotation)))
    # 相同参数给出稳定候选ID，重启和审核可以核对同一处方。
    return result.model_copy(update={'id': 'SYS-'+content_hash({
        'base': system.id, 'candidate': result.model_dump(mode='json', exclude={'id'})})[:32]})


def baseline_values(system, variables):
    surfaces = {s.id: s for s in system.surfaces}
    return np.asarray([0. if v.parameter_path.startswith('local_') else getattr(surfaces[v.object_id], v.parameter_path)
                       for v in variables], dtype=float)


def cvar(losses, alpha):
    # 精确的等权离散CVaR，尾部不足一个样本时按概率质量分配。
    ordered = np.sort(losses)[::-1]
    mass = (1-alpha)*len(ordered)
    full = int(np.floor(mass))
    return float((ordered[:full].sum() + (mass-full)*ordered[min(full, len(ordered)-1)])/mass)


class BudgetExceeded(Exception):
    pass


class Evaluator:
    def __init__(self, system, request, cancelled=None):
        self.system, self.request = system, request
        self.engine = SystemEngine()
        self.count = 0
        self.started = time.monotonic()
        self.cancelled = cancelled

    def evaluate(self, values, scenarios, samples, limit):
        req = self.request
        rules = req.requirements.hard_constraints
        records, margins, losses = [], [], []
        for scenario_id, offsets in [('NOMINAL', {})]+[(s.id, s.offsets) for s in scenarios]:
            if (self.cancelled and self.cancelled.is_set()) or time.monotonic()-self.started >= req.time_limit_s:
                raise BudgetExceeded('CANCELLED' if self.cancelled and self.cancelled.is_set() else 'TIME_LIMIT')
            shifted = np.asarray(values)+np.asarray([offsets.get(v.id, 0.) for v in req.variables])
            row = {'scenario_id': scenario_id, 'offsets': offsets, 'channels': {}, 'constraints': []}
            loss = 0.
            scenario_margins = []
            try:
                model = apply_values(self.system, req.variables, shifted)
                for channel_id in req.channel_ids:
                    if self.count >= limit:
                        raise BudgetExceeded('EVALUATION_LIMIT')
                    self.count += 1
                    relevant = [r for r in (*rules, *req.soft_objectives) if r.channel_id == channel_id]
                    wave_needed = any(r.metric in ('mode_coupling', 'coupled_power_w', 'encircled_80_radius_rad') for r in relevant)
                    if wave_needed:
                        analysis = next((a for a in req.analyses if a.channel_id == channel_id), SystemAnalysis(channel_id=channel_id))
                        summary, arrays = self.engine.evaluate(model, analysis.model_copy(update={'samples': samples}))
                    else:
                        summary, arrays, _ = self.engine.trace(model, channel_id, samples)
                    center = summary['centroid_m']
                    if center is None:
                        raise ValueError('E_DESIGN_NO_RECEIVED_RAYS')
                    metrics = {'centroid_x_m': center[0], 'centroid_y_m': center[1],
                               'received_power_w': summary['received_power_w'], 'transmission': summary['transmission']}
                    rotation, translation = frame_transforms(model)[summary['reference_frame_id']]
                    positions = ((arrays['ray_positions_m']-translation) @ rotation)[:, :2]
                    weights = arrays['ray_power_w']
                    metrics['rms_radius_m'] = float(np.sqrt(np.average(np.sum((positions-center)**2, axis=1), weights=weights)))
                    if wave_needed:
                        metrics.update({k: summary['wave'][k] for k in ('mode_coupling', 'coupled_power_w', 'encircled_80_radius_rad')})
                    row['channels'][channel_id] = metrics
                    # 非截光的追迹失败属于几何不可行，不能以余下光线的质心蒙混通过。
                    if any(n for status, n in summary['ray_status_counts'].items() if status not in ('VALID', 'CLIPPED')):
                        raise ValueError('E_DESIGN_GEOMETRY_RAY_FAILURE')
                    for rule in (r for r in rules if r.channel_id == channel_id):
                        value = metrics[rule.metric]
                        margin = (rule.limit-value if rule.sense == 'UPPER' else value-rule.limit)-rule.guard
                        scenario_margins.append(margin/rule.scale)
                        row['constraints'].append({'id': rule.id, 'value': value, 'limit': rule.limit,
                            'guard': rule.guard, 'signed_margin': margin, 'unit': rule.unit,
                            'assessment': 'PASS' if margin >= 0 else 'FAIL'})
                    for objective in (r for r in req.soft_objectives if r.channel_id == channel_id):
                        loss += objective.weight*((metrics[objective.metric]-objective.target)/objective.scale)**2
                frames = frame_transforms(model)
                for rule in req.requirements.frame_separations:
                    distance = float(np.linalg.norm(frames[rule.first_frame][1]-frames[rule.second_frame][1]))
                    margin = distance-rule.minimum_m
                    scenario_margins.append(margin/rule.scale_m)
                    row['constraints'].append({'id': rule.id, 'value': distance, 'limit': rule.minimum_m,
                        'guard': 0., 'signed_margin': margin, 'unit': 'm', 'assessment': 'PASS' if margin >= 0 else 'FAIL'})
                scenario_margins.append(1.)
            except (ValueError, FloatingPointError) as exc:
                row['error'] = str(exc)
                scenario_margins = [-1.]* (len(rules)+len(req.requirements.frame_separations)+1)
                loss = 1e6
            records.append(row)
            margins.extend(scenario_margins)
            losses.append(float(loss))
        score = float(np.mean(losses)) if req.aggregation == 'MEAN' else cvar(losses, req.cvar_alpha)
        return {'feasible': min(margins) >= 0, 'worst_margin': float(min(margins)), 'margins': margins,
                'objective': score, 'scenario_losses': losses, 'scenarios': records, 'samples': samples}


def optimize(request, cancelled=None):
    system, req = request.snapshot, request.design
    validate_design(system, req)
    evaluator = Evaluator(system, req, cancelled)
    scales = np.asarray([v.scale for v in req.variables])
    low = np.asarray([v.lower for v in req.variables])/scales
    high = np.asarray([v.upper for v in req.variables])/scales
    base = baseline_values(system, req.variables)/scales
    # 耦合变量共享同一个无量纲自由度，避免重复物理变量。
    group_ids = [('group', v.coupling_group) if v.coupling_group else ('variable', v.id) for v in req.variables]
    groups = list(dict.fromkeys(group_ids))
    indices = np.asarray([groups.index(g) for g in group_ids])
    first = [group_ids.index(g) for g in groups]
    def expand(z):
        return np.asarray(z)[indices]
    for start in [base, np.asarray([v.initial for v in req.variables])/scales,
                  *[np.asarray(s)/scales for s in req.approved_starts]]:
        if not np.allclose(start, expand(start[first]), rtol=0, atol=1e-12):
            raise ValueError('E_DESIGN_COUPLED_START')
    validation_scenarios = (*req.scenario_set, *req.validation_scenarios)
    reserve = 4*(len(validation_scenarios)+1)*len(req.channel_ids)
    search_limit = req.max_evaluations-reserve
    if search_limit < (len(req.scenario_set)+1)*len(req.channel_ids):
        raise ValueError('E_DESIGN_BUDGET_RESERVE')
    cache, history, feasible, infeasible = {}, [], [], None
    directory = Path(request.output_directory)
    def checkpoint():
        value = {'request': req.model_dump(mode='json'), 'evaluations': evaluator.count,
                 'best_feasible': feasible[:3], 'best_infeasible': infeasible, 'history': history[-100:]}
        temporary = directory/'checkpoint.tmp'
        temporary.write_bytes(canonical(value))
        temporary.replace(directory/'checkpoint.json')
    def evaluate(z):
        nonlocal infeasible
        full = expand(z)
        key = tuple(full)
        if key not in cache:
            ev = evaluator.evaluate(full*scales, req.scenario_set, req.sampling_policy.search_samples, search_limit)
            cache[key] = ev
            item = {'values': (full*scales).tolist(), 'evaluation': ev}
            if ev['feasible']:
                if not any(np.max(np.abs(np.asarray(f['values'])/scales-full)) < 1e-6 for f in feasible):
                    feasible.append(item)
                    feasible.sort(key=lambda f: f['evaluation']['objective'])
                    del feasible[3:]
            elif infeasible is None or ev['worst_margin'] > infeasible['evaluation']['worst_margin']:
                infeasible = item
            history.append({'evaluations': evaluator.count, 'objective': ev['objective'], 'worst_margin': ev['worst_margin']})
            checkpoint()
        return cache[key]
    termination, solver_messages = 'CONVERGED', []
    starts = [base[first], np.asarray([v.initial for v in req.variables])[first]/scales[first]]
    starts += [(np.asarray(s)/scales)[first] for s in req.approved_starts]
    unique_starts = []
    for start in starts:
        if not any(np.array_equal(start, old) for old in unique_starts):
            unique_starts.append(start)
    if len(unique_starts) > 6:
        raise ValueError('E_DESIGN_START_COUNT: 原设计之外最多5个批准初值')
    try:
        for start in unique_starts:
            initial = evaluate(start)
            if not initial['feasible']:
                # Epigraph可行性恢复：最小化最大归一化违例，保留独立约束。
                recovered = minimize(lambda y: y[-1], np.r_[start, max(0., -initial['worst_margin'])],
                    method='SLSQP', bounds=list(zip(low[first], high[first]))+[(0., None)],
                    constraints=[{'type': 'ineq', 'fun': lambda y: np.asarray(evaluate(y[:-1])['margins'])+y[-1]}],
                    options={'maxiter': 80, 'ftol': 1e-10, 'eps': 1e-5})
                start = recovered.x[:-1]
                solver_messages.append({'phase': 'RESTORE', 'success': bool(recovered.success), 'message': str(recovered.message)})
            if evaluate(start)['feasible']:
                result = minimize(lambda z: evaluate(z)['objective'], start, method='SLSQP',
                    bounds=list(zip(low[first], high[first])),
                    constraints=[{'type': 'ineq', 'fun': lambda z: np.asarray(evaluate(z)['margins'])}],
                    options={'maxiter': 100, 'ftol': 1e-10, 'eps': 1e-5})
                evaluate(result.x)
                solver_messages.append({'phase': 'OBJECTIVE', 'success': bool(result.success), 'message': str(result.message)})
        if not feasible:
            termination = 'INFEASIBLE_SEARCH'
        elif any(not m['success'] for m in solver_messages):
            termination = 'SOLVER_STOPPED'
    except BudgetExceeded as exc:
        termination = str(exc)
    # 独立重新建模、加密采样；原设计和候选使用相同验证场景。
    before, candidates = None, []
    try:
        before = evaluator.evaluate(base*scales, validation_scenarios,
                                    req.sampling_policy.validation_samples, req.max_evaluations)
        for item in feasible[:3]:
            validation = evaluator.evaluate(item['values'], validation_scenarios,
                                             req.sampling_policy.validation_samples, req.max_evaluations)
            candidates.append(dict(item, validation=validation))
    except BudgetExceeded as exc:
        termination = str(exc)
    candidates.sort(key=lambda c: (not c['validation']['feasible'], c['validation']['objective']))
    best = next((c for c in candidates if c['validation']['feasible']), None)
    if best is None and candidates and termination == 'CONVERGED':
        termination = 'VALIDATION_FAILED'
    return {'kind': 'DESIGN_RESULT', 'base_snapshot': system.id, 'request_hash': content_hash(req),
        'request': req.model_dump(mode='json'), 'termination': termination, 'solver_messages': solver_messages,
        'evaluations': evaluator.count, 'elapsed_s': time.monotonic()-evaluator.started,
        'before': before, 'candidates': candidates, 'best_infeasible': infeasible, 'history': history[-100:],
        'candidate_values': best['values'] if best else None, 'feasible': best is not None,
        'diff': [{'object_id': v.object_id, 'parameter_path': v.parameter_path, 'unit': v.unit,
                  'before': float(b), 'after': float(a)} for v, b, a in zip(req.variables, base*scales, best['values'])] if best else [],
        'qualification': 'UNQUALIFIED_REFERENCE', 'uncovered': [
            '有限参考场景不代表统计置信或全部工况；种子为输入场景集的来源标签，未自动生成分布',
            '未评价实体质量、实体碰撞/边缘厚度、强度、热真空、工艺分辨率或测量不确定度',
            '局部约束优化不证明全局最优或不可行性；非球面系数与离散拓扑尚未开放']}
