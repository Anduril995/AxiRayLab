"""Optiland平面几何/反射适配；长度m，传入库的波长µm；版本从发行元数据读取。"""
from typing import Protocol

import numpy as np
from scipy.spatial.transform import Rotation

from axiraylab.compute.numerics import unit_vector, update_pose_local
from axiraylab.contracts import MetricResult, OpticalModelSnapshot, TraceResult


class OpticalEngine(Protocol):
    def trace(self, model: OpticalModelSnapshot) -> TraceResult: ...


def mirror_pose(model):
    w, x, y, z = model.frame.quaternion_wxyz
    r = Rotation.from_quat([x, y, z, w]).as_matrix()
    r, t = update_pose_local(r, model.frame.translation_m, [0., model.beta_rad, 0.],
                             [0., 0., 0.], model.frame.pivot_local_m)
    dz, rx, ry = model.support_pose
    # 支撑的局部增量右乘；平移也进入镜面实际位置，不能仅修正角度。
    r, t = update_pose_local(r, t, [rx, ry, 0.], [0., 0., dz], model.frame.pivot_local_m)
    return t, r @ unit_vector(model.normal_local)


class OptilandEngine:
    def capabilities(self):
        return {'engine': 'optiland', 'geometry': ['PLANE'], 'interactions': ['REFLECT', 'DETECT'],
                'qualified': 'REFERENCE_ONLY', 'wave': False, 'aperture': False}

    def _plane(self, origin, direction, point, normal, wavelength_m, reflect):
        from optiland.coordinate_system import CoordinateSystem
        from optiland.geometries.plane import Plane
        from optiland.rays.real_rays import RealRays
        n = unit_vector(normal)
        # 显式构建surface局部架；避免依赖上游Euler角约定。
        helper = np.array([0., 1., 0.]) if abs(n[1]) < .9 else np.array([1., 0., 0.])
        ex = unit_vector(np.cross(helper, n))
        basis = np.column_stack((ex, np.cross(n, ex), n))
        o = basis.T @ (np.asarray(origin)-point)
        d = basis.T @ unit_vector(direction)
        if abs(d[2]) < 1e-14:
            raise ValueError('E_NO_INTERSECTION: 光线平行')
        ray = RealRays(*[np.array([float(v)], dtype=np.float64) for v in (*o, *d, 1., wavelength_m*1e6)])
        plane = Plane(CoordinateSystem())
        distance = float(plane.distance(ray)[0])
        if not np.isfinite(distance) or distance <= 1e-12:
            raise ValueError('E_NO_INTERSECTION: 无前向交点')
        ray.x += distance*ray.L
        ray.y += distance*ray.M
        ray.z += distance*ray.N
        if reflect:
            ray.reflect(*plane.surface_normal(ray))
        hit = basis @ np.array([ray.x[0], ray.y[0], ray.z[0]]) + point
        out = basis @ np.array([ray.L[0], ray.M[0], ray.N[0]])
        return hit, unit_vector(out)

    def trace(self, model):
        from importlib.metadata import version
        point, normal = mirror_pose(model)
        hit, out = self._plane(model.source_origin_m, model.source_direction, point, normal, model.wavelength_m, True)
        det, _ = self._plane(hit, out, np.array(model.detector_point_m), model.detector_normal, model.wavelength_m, False)
        values = (float(det[2]-model.detector_point_m[2]), float(np.arctan2(out[2], out[0])))
        return TraceResult(snapshot_id=model.id, engine_version='optiland-'+version('optiland'),
            points_m=tuple(tuple(float(v) for v in p) for p in (model.source_origin_m, hit, det)),
            outgoing_direction=tuple(float(v) for v in out),
            metrics=tuple(MetricResult(id=name, snapshot_id=model.id, value_si=value, unit_si=unit)
                          for name, value, unit in zip(('detector.z_shift', 'outgoing.z_angle'), values, ('m', 'rad'))))
