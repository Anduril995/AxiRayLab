"""固定多输出小模型与离散TIF参考计算；不输出机床指令。"""
import numpy as np
from scipy import sparse

from axiraylab.compute.measurement import covariance_matrix
from axiraylab.process_contracts import BondModel, TifResult


def matrix_tuple(value):
    return tuple(tuple(float(x) for x in row) for row in value)


def fit_bond(req):
    features = np.asarray(req.features).reshape(len(req.features), len(req.feature_names))
    center = features.mean(axis=0)
    scale = features.std(axis=0)
    if np.any(scale <= 0):
        raise ValueError('E_BOND_FEATURE_CONSTANT')
    x = np.column_stack((np.ones(len(features)), (features-center)/scale))
    if np.linalg.matrix_rank(x) != x.shape[1] or np.linalg.cond(x) > 1e8:
        raise ValueError('E_BOND_UNIDENTIFIABLE')
    tolerances = np.asarray(req.acceptance_tolerance)
    y = np.asarray(req.changes_pose)
    coefficients = np.linalg.lstsq(x, y/tolerances, rcond=None)[0]*tolerances
    residual = y-x@coefficients
    covariance = residual.T@residual/(len(y)-x.shape[1])
    measurement = covariance_matrix(req.measurement_covariance)
    process = covariance-measurement
    accepted = True
    try:
        covariance_matrix(process)
    except ValueError:
        process = None
        accepted = False
    test = np.asarray(req.test_features).reshape(len(req.test_features), len(req.feature_names))
    errors = np.asarray(req.test_changes_pose)-np.column_stack((np.ones(len(test)), (test-center)/scale))@coefficients
    if np.any(abs(errors) > tolerances) or np.any(test < features.min(axis=0)) or np.any(test > features.max(axis=0)):
        accepted = False
    return BondModel(id=req.model_id, frame_id=req.frame_id, glue_id=req.glue_id, batch_id=req.batch_id,
        temperature_range_k=req.temperature_range_k, feature_names=req.feature_names, feature_units=req.feature_units,
        feature_center=tuple(float(x) for x in center), feature_scale=tuple(float(x) for x in scale),
        feature_lower=tuple(float(x) for x in features.min(axis=0)), feature_upper=tuple(float(x) for x in features.max(axis=0)),
        coefficients=matrix_tuple(coefficients), gram_inverse=matrix_tuple(np.linalg.solve(x.T@x, np.eye(x.shape[1]))),
        residual_covariance=matrix_tuple(covariance), process_covariance=matrix_tuple(process) if process is not None else None,
        measurement_covariance=req.measurement_covariance, accepted=accepted,
        heldout_errors=tuple(tuple(float(v) for v in row) for row in errors))


def predict_bond(model, features, glue_id, batch_id, temperature_k):
    if (not model.accepted or model.process_covariance is None or glue_id != model.glue_id or batch_id != model.batch_id or
            not model.temperature_range_k[0] <= temperature_k <= model.temperature_range_k[1]):
        raise ValueError('E_BOND_DOMAIN_OR_NOISE: 缺少合格参考模型、批次超域或噪声无法分离')
    features = np.asarray(features)
    if features.shape != (len(model.feature_names),) or np.any(features < model.feature_lower) or np.any(features > model.feature_upper):
        raise ValueError('E_BOND_FEATURE_DOMAIN')
    x = np.r_[1., (features-model.feature_center)/model.feature_scale]
    mean = x@np.asarray(model.coefficients)
    latent = float(x@np.asarray(model.gram_inverse)@x)*np.asarray(model.residual_covariance)
    actual = latent+np.asarray(model.process_covariance)
    measured = actual+np.asarray(model.measurement_covariance)
    return mean, actual, measured


def solve_tif(req):
    import osqp
    b = np.asarray(req.response_m_per_s)
    y = np.asarray(req.height_error_m)
    valid = np.asarray(req.valid)
    scale = np.asarray(req.maximum_dwell_s)
    a = b[valid]*scale/req.residual_tolerance_m
    target = y[valid]/req.residual_tolerance_m
    p = 2*a.T@a + np.eye(len(scale))*1e-12
    upper = np.where(req.forbidden_positions, 0., 1.)
    constraints = np.vstack((np.eye(len(scale)), b*scale/np.asarray(req.maximum_removal_m)[:, None]))
    solver = osqp.OSQP()
    solver.setup(P=sparse.csc_matrix(p), q=-2*a.T@target, A=sparse.csc_matrix(constraints),
        l=np.zeros(len(scale)+len(y)), u=np.r_[upper, np.ones(len(y))],
        verbose=False, eps_abs=1e-9, eps_rel=1e-9, max_iter=20000, polishing=True)
    result = solver.solve(raise_error=False)
    if result.x is None or not np.isfinite(result.x).all():
        raise ValueError('E_TIF_SOLVER: '+result.info.status)
    # 舍弃求解器浮点负零，再按真实m/s×s重算全部物理约束。
    dwell = np.clip(result.x, 0., upper)*scale
    removal = b@dwell
    residual = y-removal
    feasible = bool(result.info.status_val == 1 and np.all(removal <= np.asarray(req.maximum_removal_m)*(1+1e-10))
                    and np.all(abs(residual[valid]) <= req.residual_tolerance_m))
    return TifResult(request=req, dwell_s=tuple(float(x) for x in dwell), removal_m=tuple(float(x) for x in removal),
        residual_m=tuple(float(x) for x in residual), solver_status=result.info.status, feasible=feasible,
        diagnostics=('离散响应B单位m/s，驻留t单位s；B@t不再乘像素面积',
                     '保留原始绝对基准，mask仅用于质量目标，材料余量在全部像素检查',
                     '尚未将结果回灌全部光路；仅参考TIF建议，禁止加工工单和机床执行'))
