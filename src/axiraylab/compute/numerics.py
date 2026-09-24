"""Reference geometry, inference and manufacturing-compensation calculations.

Scope: ideal surfaces and explicitly supplied local linear models. No material,
fixture, bondline, instrument or manufacturing qualification is implied.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy.linalg import solve_triangular
from scipy.optimize import lsq_linear
from scipy.spatial.transform import Rotation

FloatArray = NDArray[np.float64]


class NumericalInputError(ValueError):
    """The supplied numerical object violates the reference contract."""


class TotalInternalReflection(NumericalInputError):
    """No transmitted ray exists for the supplied interface and incident ray."""


def finite_array(value: ArrayLike, *, ndim: int | None = None) -> FloatArray:
    arr = np.asarray(value, dtype=np.float64)
    if not np.all(np.isfinite(arr)):
        raise NumericalInputError("All numerical inputs must be finite.")
    if ndim is not None and arr.ndim != ndim:
        raise NumericalInputError(f"Expected ndim={ndim}; got {arr.ndim}.")
    return arr


def unit_vector(value: ArrayLike) -> FloatArray:
    v = finite_array(value, ndim=1)
    if v.shape != (3,):
        raise NumericalInputError("A 3D vector is required.")
    norm = float(np.linalg.norm(v))
    if norm < 1e-30:
        raise NumericalInputError("A nonzero direction is required.")
    return v / norm


def reflect(direction: ArrayLike, normal: ArrayLike) -> FloatArray:
    d, n = unit_vector(direction), unit_vector(normal)
    return unit_vector(d - 2.0 * float(d @ n) * n)


def refract(direction: ArrayLike, normal_to_incident_medium: ArrayLike,
            n_incident: float, n_transmitted: float) -> FloatArray:
    """Refract a unit ray; caller must orient normal into the incident medium."""
    d = unit_vector(direction)
    n = unit_vector(normal_to_incident_medium)
    if not np.isfinite([n_incident, n_transmitted]).all() or min(n_incident, n_transmitted) <= 0:
        raise NumericalInputError("Refractive indices must be finite and positive.")
    ci = -float(d @ n)
    if ci < -1e-14:
        raise NumericalInputError("Interface normal is oriented away from the incident medium.")
    ci = float(np.clip(ci, 0.0, 1.0))
    eta = n_incident / n_transmitted
    kt = 1.0 - eta * eta * (1.0 - ci * ci)
    if kt < -1e-14:
        raise TotalInternalReflection("No real transmitted direction.")
    kt = max(0.0, kt)  # Round-off at the exact critical angle only.
    return unit_vector(eta * d + (eta * ci - np.sqrt(kt)) * n)


def plane_intersection(origin_m: ArrayLike, direction: ArrayLike,
                       point_m: ArrayLike, normal: ArrayLike,
                       min_distance_m: float = 1e-12) -> tuple[FloatArray, float]:
    o, p = finite_array(origin_m, ndim=1), finite_array(point_m, ndim=1)
    d, n = unit_vector(direction), unit_vector(normal)
    if o.shape != (3,) or p.shape != (3,):
        raise NumericalInputError("Origins and plane points must be 3D.")
    if not np.isfinite(min_distance_m) or min_distance_m < 0:
        raise NumericalInputError("Minimum distance must be finite and nonnegative.")
    denom = float(d @ n)
    if abs(denom) < 1e-14:
        raise NumericalInputError("Ray is parallel to the plane.")
    distance = float((p - o) @ n) / denom
    if distance < min_distance_m:
        raise NumericalInputError("No forward intersection beyond the distance threshold.")
    return o + distance * d, distance


def update_pose_local(rotation: ArrayLike, translation_m: ArrayLike,
                      rotation_increment_rad: ArrayLike, translation_increment_m: ArrayLike,
                      pivot_local_m: ArrayLike) -> tuple[FloatArray, FloatArray]:
    """Apply a right-multiplied local rotation about an explicitly named pivot."""
    r = finite_array(rotation, ndim=2)
    t, dr, dt, pivot = [finite_array(x, ndim=1) for x in (
        translation_m, rotation_increment_rad, translation_increment_m, pivot_local_m)]
    if r.shape != (3, 3) or any(x.shape != (3,) for x in (t, dr, dt, pivot)):
        raise NumericalInputError("Invalid rigid-transform shape.")
    if not np.allclose(r.T @ r, np.eye(3), atol=1e-12, rtol=0) or np.linalg.det(r) < 0:
        raise NumericalInputError("Rotation must be a proper orthogonal matrix.")
    q = Rotation.from_rotvec(dr).as_matrix()
    return r @ q, t + r @ (pivot - q @ pivot) + r @ dt


def support_matrix(support_xy_m: ArrayLike) -> FloatArray:
    """Map q=[dz, dtheta_x, dtheta_y] to support heights: s=S q."""
    xy = finite_array(support_xy_m, ndim=2)
    if xy.shape != (3, 2):
        raise NumericalInputError("Exactly three support XY coordinates are required.")
    s = np.column_stack((np.ones(3), xy[:, 1], -xy[:, 0]))
    scale = max(float(np.linalg.norm(xy, axis=1).max()), 1e-12)
    scaled = s @ np.diag([1.0, 1.0 / scale, 1.0 / scale])
    if np.linalg.matrix_rank(scaled, tol=1e-10) != 3:
        raise NumericalInputError("Support points must be non-collinear.")
    # 条件数基于长度归一化矩阵，拒绝接近共线导致的数值放大。
    if np.linalg.cond(scaled) > 1e8:
        raise NumericalInputError("E_SUPPORT_CONDITION: 支撑几何病态")
    return s


def support_pose_from_removal(support_xy_m: ArrayLike, removal_m: ArrayLike) -> FloatArray:
    removal = finite_array(removal_m, ndim=1)
    if removal.shape != (3,) or np.any(removal < 0):
        raise NumericalInputError("Three nonnegative material-removal amounts are required.")
    return np.linalg.solve(support_matrix(support_xy_m), -removal)


@dataclass(frozen=True)
class CompensationResult:
    removal_m: FloatArray
    residual_observables: FloatArray
    scaled_residual: FloatArray
    feasible: bool
    solver_success: bool


def solve_support_compensation(
    support_xy_m: ArrayLike,
    optical_jacobian: ArrayLike,
    current_observables: ArrayLike,
    target_observables: ArrayLike,
    observable_tolerances: ArrayLike,
    max_removal_m: ArrayLike,
    removal_scale_m: float = 1e-7,
) -> CompensationResult:
    """Solve a bounded local linear support-removal problem.

    This solves y_new = y_current + J * (-S^{-1} removal).
    Feasibility means each supplied observable lies within its tolerance;
    final nonlinear optics, process scatter, and physical review remain separate.
    """
    s = support_matrix(support_xy_m)
    j = finite_array(optical_jacobian, ndim=2)
    y, target, tol, upper = [finite_array(a, ndim=1) for a in (
        current_observables, target_observables, observable_tolerances, max_removal_m)]
    if j.shape != (len(y), 3) or target.shape != y.shape or tol.shape != y.shape:
        raise NumericalInputError("Jacobian and observable dimensions do not match.")
    if upper.shape != (3,) or np.any(upper <= 0) or np.any(tol <= 0):
        raise NumericalInputError("Positive upper removal limits and tolerances are required.")
    if not np.isfinite(removal_scale_m) or removal_scale_m <= 0:
        raise NumericalInputError("Removal scale must be positive and finite.")
    response = -np.linalg.solve(s.T, j.T).T  # -J S^-1; avoid explicit inverse.
    a_scaled = response * removal_scale_m / tol[:, None]
    b_scaled = (target - y) / tol
    result = lsq_linear(a_scaled, b_scaled, bounds=(np.zeros(3), upper / removal_scale_m),
                        method="bvls", tol=1e-12, max_iter=1000)
    removal = result.x * removal_scale_m
    residual = y + response @ removal - target
    scaled = residual / tol
    feasible = bool(result.success and np.all(np.abs(scaled) <= 1.0 + 1e-9)
                    and np.all(removal >= -1e-18) and np.all(removal <= upper + 1e-18))
    return CompensationResult(removal, residual, scaled, feasible, bool(result.success))


def central_jacobian(function: Callable[[FloatArray], ArrayLike],
                     state: ArrayLike, steps: ArrayLike) -> FloatArray:
    x, h = finite_array(state, ndim=1), finite_array(steps, ndim=1)
    if x.shape != h.shape or np.any(h <= 0):
        raise NumericalInputError("A positive finite step per state is required.")
    baseline = finite_array(function(x.copy()), ndim=1)
    columns = []
    for index in range(len(x)):
        plus, minus = x.copy(), x.copy()
        plus[index] += h[index]
        minus[index] -= h[index]
        a, b = finite_array(function(plus), ndim=1), finite_array(function(minus), ndim=1)
        if a.shape != baseline.shape or b.shape != baseline.shape:
            raise NumericalInputError("Observable dimensions changed during differentiation.")
        columns.append((a - b) / (2.0 * h[index]))
    return np.column_stack(columns)


@dataclass(frozen=True)
class ObservabilityResult:
    rank: int
    singular_values: FloatArray
    nullspace_scaled: FloatArray
    decision_null_leakage: float
    decision_identifiable: bool


def observability(jacobian: ArrayLike, measurement_covariance: ArrayLike,
                  state_scales: ArrayLike, decision_matrix: ArrayLike,
                  relative_rank_threshold: float = 1e-10,
                  decision_null_tolerance: float = 1e-9) -> ObservabilityResult:
    """Diagnose information in measurements only, never in a regularizing prior.

    Rank is a mathematical diagnostic. Noise-amplification and process error
    budgets must still pass before a physical decision is approved.
    """
    j, cov = finite_array(jacobian, ndim=2), finite_array(measurement_covariance, ndim=2)
    scales, decision = finite_array(state_scales, ndim=1), finite_array(decision_matrix, ndim=2)
    if cov.shape != (j.shape[0], j.shape[0]) or scales.shape != (j.shape[1],):
        raise NumericalInputError("Covariance/scaling dimensions do not match.")
    if decision.shape[1] != j.shape[1] or np.any(scales <= 0):
        raise NumericalInputError("Decision matrix or state scales are invalid.")
    if not np.allclose(cov, cov.T, rtol=1e-12, atol=0):
        raise NumericalInputError("Measurement covariance must be symmetric.")
    if not np.isfinite([relative_rank_threshold, decision_null_tolerance]).all():
        raise NumericalInputError("Finite diagnostic tolerances are required.")
    if not (0 < relative_rank_threshold < 1) or decision_null_tolerance <= 0:
        raise NumericalInputError("Invalid diagnostic tolerances.")
    try:
        chol = np.linalg.cholesky(cov)
    except np.linalg.LinAlgError as exc:
        raise NumericalInputError("Measurement covariance must be positive definite.") from exc
    a = solve_triangular(chol, j * scales[None, :], lower=True)
    _, sv, vt = np.linalg.svd(a, full_matrices=True)
    cutoff = relative_rank_threshold * (float(sv[0]) if sv.size else 0.0)
    rank = int(np.sum(sv > cutoff))
    null = vt[rank:].T
    h_scaled = decision * scales[None, :]
    leakage = float(np.linalg.norm(h_scaled @ null, ord=2)) if null.shape[1] else 0.0
    reference = max(float(np.linalg.norm(h_scaled, ord=2)), np.finfo(float).tiny)
    relative_leakage = leakage / reference
    return ObservabilityResult(rank, sv, null, relative_leakage,
                               bool(relative_leakage <= decision_null_tolerance))


def gaussian_coupling(displacement_m: float, tilt_rad: float,
                      waist_radius_m: float, wavelength_m: float) -> float:
    """Matched scalar Gaussian modes; paraxial tilt, common waist plane, no clipping/loss."""
    values = np.asarray([displacement_m, tilt_rad, waist_radius_m, wavelength_m], dtype=float)
    if not np.isfinite(values).all() or waist_radius_m <= 0 or wavelength_m <= 0:
        raise NumericalInputError("Finite values and positive waist/wavelength are required.")
    exponent = (displacement_m / waist_radius_m) ** 2 + (
        np.pi * waist_radius_m * tilt_rad / wavelength_m) ** 2
    return float(np.exp(-exponent))


def scalar_overlap(field: ArrayLike, mode: ArrayLike, pixel_area_m2: float) -> float:
    e, u = np.asarray(field, dtype=np.complex128), np.asarray(mode, dtype=np.complex128)
    if e.shape != u.shape or e.ndim != 2 or not np.isfinite(e).all() or not np.isfinite(u).all():
        raise NumericalInputError("Two same-shaped finite 2D complex fields are required.")
    if not np.isfinite(pixel_area_m2) or pixel_area_m2 <= 0:
        raise NumericalInputError("Pixel area must be finite and positive.")
    pe = float(np.vdot(e, e).real * pixel_area_m2)
    pu = float(np.vdot(u, u).real * pixel_area_m2)
    if min(pe, pu) <= np.finfo(float).tiny:
        raise NumericalInputError("Field power is zero or underflowed.")
    result = abs(np.vdot(u, e) * pixel_area_m2) ** 2 / (pe * pu)
    if result > 1 + 1e-10:
        raise NumericalInputError("Overlap exceeds energy bounds.")
    return float(np.clip(result, 0, 1))


def removal_forward(response_m_per_s: ArrayLike, dwell_s: ArrayLike) -> FloatArray:
    b, t = finite_array(response_m_per_s, ndim=2), finite_array(dwell_s, ndim=1)
    if b.shape[1] != len(t) or np.any(b < 0) or np.any(t < 0):
        raise NumericalInputError("A nonnegative discrete TIF and dwell vector are required.")
    return b @ t  # Discrete dwell convention: no extra pixel-area factor.


def folded_mirror_observation(tilt_y_rad: float, detector_distance_m: float = 0.2) -> FloatArray:
    """Ideal +Z input, one 45-degree flat mirror, fixed X-normal detector.

    Returns [detector z displacement (m), outgoing z angle (rad)].
    The mirror pivots about its optical intercept. This is a reference example.
    """
    if not np.isfinite([tilt_y_rad, detector_distance_m]).all() or detector_distance_m <= 0:
        raise NumericalInputError("Finite angle and positive detector distance are required.")
    mirror_point = np.array([0.0, 0.0, 0.1])
    normal = Rotation.from_rotvec([0.0, tilt_y_rad, 0.0]).apply(unit_vector([-1, 0, 1]))
    hit, _ = plane_intersection([0, 0, 0], [0, 0, 1], mirror_point, normal)
    out = reflect([0, 0, 1], normal)
    detector_hit, _ = plane_intersection(hit, out, [detector_distance_m, 0, 0.1], [1, 0, 0])
    return np.array([detector_hit[2] - 0.1, np.arctan2(out[2], out[0])], dtype=np.float64)
