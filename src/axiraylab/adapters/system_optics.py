"""SI顺序追迹；Optiland负责解析曲面、法向和光学交互，产品检查物理域。"""
from importlib.metadata import version

import numpy as np
from scipy.interpolate import RectBivariateSpline
from scipy.optimize import brentq
from scipy.spatial.transform import Rotation

from axiraylab.compute.numerics import update_pose_local
from axiraylab.optical_contracts import OpticalSystem


def frame_transforms(system):
    frames = {f.id: f for f in system.frames}
    result = {'WORLD': (np.eye(3), np.zeros(3))}

    def resolve(name):
        if name not in result:
            frame = frames[name]
            parent_r, parent_t = resolve(frame.parent_id)
            w, x, y, z = frame.quaternion_wxyz
            r = Rotation.from_quat([x, y, z, w]).as_matrix()
            result[name] = parent_r @ r, parent_t + parent_r @ frame.translation_m
        return result[name]

    for name in frames:
        resolve(name)
    return result


def patched_frame(system, patch):
    data = system.model_dump(mode='python')
    found = False
    for frame in data['frames']:
        if frame['id'] != patch.frame_id:
            continue
        found = True
        w, x, y, z = frame['quaternion_wxyz']
        r = Rotation.from_quat([x, y, z, w]).as_matrix()
        r, t = update_pose_local(r, frame['translation_m'], patch.rotation_local_rad,
                                 patch.translation_local_m, frame['pivot_local_m'])
        x, y, z, w = Rotation.from_matrix(r).as_quat(canonical=True)
        frame['quaternion_wxyz'] = tuple(float(v) for v in (w, x, y, z))
        frame['translation_m'] = tuple(float(v) for v in t)
    if not found:
        raise ValueError('E_FRAME_REFERENCE')
    from axiraylab.contracts import new_id
    data['id'] = new_id('SYS')
    return OpticalSystem.model_validate(data)


def make_rays(origin, direction, wavelength):
    from optiland.rays.real_rays import RealRays
    return RealRays(*[np.asarray(v, dtype=np.float64).copy() for v in
                     (*origin.T, *direction.T, np.ones(len(origin)), np.full(len(origin), wavelength*1e6))])


def segment_caustics(paths, valid, samples, dx):
    """检查相邻面间Jacobian行列式的二次式，识别穿越焦点的双根。"""
    from scipy.ndimage import binary_erosion
    mask = binary_erosion(valid.reshape(samples, samples), border_value=1)
    if not mask.any():
        return True
    for start, end in zip(paths, paths[1:]):
        normal = np.mean((end-start)[valid], axis=0)
        if np.linalg.norm(normal) < 1e-12:
            return True
        normal /= np.linalg.norm(normal)
        helper = np.array([0., 1., 0.]) if abs(normal[1]) < .9 else np.array([1., 0., 0.])
        ex = np.cross(helper, normal)
        ex /= np.linalg.norm(ex)
        ey = np.cross(normal, ex)
        matrices = []
        for positions in (start, end):
            xy = (positions @ np.column_stack((ex, ey))).reshape(samples, samples, 2)
            x_y, x_x = np.gradient(xy[:, :, 0], dx, dx)
            y_y, y_x = np.gradient(xy[:, :, 1], dx, dx)
            matrices.append((x_x[mask], x_y[mask], y_x[mask], y_y[mask]))
        a, b, c, d = matrices[0]
        da, db, dc, dd = [v-u for u, v in zip(matrices[0], matrices[1])]
        p0 = a*d-b*c
        p1 = a*dd+da*d-b*dc-db*c
        p2 = da*dd-db*dc
        if np.any(np.abs(p0) < 1e-9) or np.any(np.abs(p0+p1+p2) < 1e-9):
            return True
        linear = np.abs(p2) < 1e-12
        roots = np.divide(-p0, p1, out=np.full_like(p0, np.inf), where=np.abs(p1) > 1e-12)
        if np.any(linear & (roots > 0) & (roots < 1)):
            return True
        discriminant = p1*p1-4*p2*p0
        real = (~linear) & (discriminant >= -1e-10*np.maximum(p1*p1, 1e-12))
        for sign in (-1, 1):
            roots = np.divide(-p1+sign*np.sqrt(np.maximum(discriminant, 0)), 2*p2,
                              out=np.full_like(p0, np.inf), where=~linear)
            if np.any(real & (roots > 0) & (roots < 1)):
                return True
    return False


class SurfaceGeometry:
    def __init__(self, surface):
        from optiland.coordinate_system import CoordinateSystem
        from optiland.geometries.even_asphere import EvenAsphere
        from optiland.geometries.plane import Plane
        from optiland.geometries.standard import StandardGeometry
        self.surface = surface
        self.spline = None
        if surface.grid:
            grid = surface.grid
            self.spline = RectBivariateSpline(grid.y_m, grid.x_m, np.asarray(grid.sag_m), kx=3, ky=3, s=0)
            self.library = None
        elif surface.geometry == 'EVEN_ASPHERE':
            self.library = EvenAsphere(CoordinateSystem(),
                1/surface.curvature_per_m if surface.curvature_per_m else np.inf, surface.conic,
                coefficients=[0., *surface.even_coefficients])
        elif surface.curvature_per_m:
            self.library = StandardGeometry(CoordinateSystem(), 1/surface.curvature_per_m, surface.conic)
        else:
            self.library = Plane(CoordinateSystem())

    def sag(self, x, y):
        if self.spline:
            grid = self.surface.grid
            if np.any((x < grid.x_m[0]) | (x > grid.x_m[-1]) | (y < grid.y_m[0]) | (y > grid.y_m[-1])):
                raise ValueError('E_GRID_DOMAIN')
            return self.spline.ev(y, x)
        with np.errstate(invalid='ignore', divide='ignore'):
            return self.library.sag(x, y)

    def normals(self, rays):
        if self.spline:
            sx = self.spline.ev(rays.y, rays.x, dx=0, dy=1)
            sy = self.spline.ev(rays.y, rays.x, dx=1, dy=0)
            vectors = np.column_stack((-sx, -sy, np.ones(len(sx))))
        else:
            vectors = np.column_stack(self.library.surface_normal(rays))
        return vectors / np.linalg.norm(vectors, axis=1)[:, None]

    def distance(self, origin, direction, wavelength):
        rays = make_rays(origin, direction, wavelength)
        if self.surface.geometry in ('PLANE', 'SPHERE', 'CONIC'):
            with np.errstate(all='ignore'):
                return np.asarray(self.library.distance(rays), dtype=np.float64)
        # 曲面片的有限圆柱/高度包络限定搜索范围；无括根不调用无界Newton。
        surface = self.surface
        radius = surface.aperture_radius_m
        c, k = surface.curvature_per_m, surface.conic
        domain = 1-(1+k)*c*c*radius*radius
        if domain <= 1e-12:
            raise ValueError('E_GEOMETRY_DOMAIN: 口径跨越斜率奇异域')
        bound = abs(c)*radius*radius + sum(abs(a)*radius**(4+2*j) for j, a in enumerate(surface.even_coefficients))
        if self.spline:
            bound = float(np.max(np.abs(self.spline.get_coeffs())))
        bound += 1e-10
        distances = np.full(len(origin), np.nan)
        for i, (o, d) in enumerate(zip(origin, direction)):
            if abs(d[2]) < 1e-10:
                continue
            low, high = sorted(((-bound-o[2])/d[2], (bound-o[2])/d[2]))
            low = max(low, 1e-12)
            if high <= low:
                continue

            def residual(t):
                p = o+t*d
                return float(p[2]-self.sag(p[0], p[1]))

            # 分段检测保留首个正根，避免选择球壳背支或跳过非球面的近根。
            grid = np.linspace(low, high, 33)
            try:
                values = [residual(t) for t in grid]
                for left, right, a, b in zip(grid, grid[1:], values, values[1:]):
                    if np.isfinite(a+b) and a*b <= 0:
                        distances[i] = brentq(residual, left, right, xtol=1e-14, rtol=1e-14, maxiter=80)
                        break
            except ValueError:
                continue
        return distances


class SystemEngine:
    def capabilities(self):
        return {'engine': 'optiland', 'version': version('optiland'),
                'geometry': ['PLANE', 'SPHERE', 'CONIC', 'EVEN_ASPHERE', 'GRID_SAG'],
                'interactions': ['REFLECT', 'REFRACT', 'PASS', 'DETECT'],
                'grid': 'complete cubic spline; no missing cells or extrapolation',
                'materials': 'explicit constant index within declared wavelength band',
                'qualification': 'UNQUALIFIED_REFERENCE'}

    def validate(self, model):
        OpticalSystem.model_validate_json(model.model_dump_json())
        return {'valid': True, 'capabilities': self.capabilities()}

    def export_neutral(self, model):
        return model.model_dump(mode='json')

    def evaluate(self, model, analysis):
        from axiraylab.adapters.wave import propagate
        summary, arrays, state = self.trace(model, analysis.channel_id, analysis.samples)
        wave, fields = propagate(state, analysis)
        summary['wave'] = wave
        arrays.update(fields)
        return summary, arrays

    def trace(self, model, channel_id, samples=32):
        channel = next((c for c in model.channels if c.id == channel_id), None)
        if channel is None:
            raise ValueError('E_CHANNEL_REFERENCE')
        frames = frame_transforms(model)
        source = next(s for s in model.sources if s.id == channel.source_id)
        source_r, source_t = frames[source.frame_id]
        dx = 2*source.half_width_m/samples
        axis = (np.arange(samples)-(samples-1)/2)*dx
        xx, yy = np.meshgrid(axis, axis)
        source_points = np.column_stack((xx.ravel(), yy.ravel(), np.zeros(xx.size))) + source.origin_m
        positions = source_points @ source_r.T + source_t
        directions = np.tile(source_r @ source.direction, (len(positions), 1))
        input_weights = source.power_w * 2/(np.pi*source.waist_radius_m**2) * np.exp(
            -2*(xx.ravel()**2+yy.ravel()**2)/source.waist_radius_m**2)*dx*dx
        weights = input_weights.copy()
        opl = np.zeros(len(positions))
        compensation = np.zeros(len(positions))
        status = np.full(len(positions), 'VALID', dtype='<U20')
        failed = np.full(len(positions), '', dtype='<U128')
        paths = [positions.copy()]
        surfaces = {s.id: s for s in model.surfaces}
        materials = {m.id: m.refractive_index for m in model.materials}
        for step in channel.ordered_interactions:
            surface = surfaces[step.surface_id]
            r, t = frames[surface.frame_id]
            geometry = SurfaceGeometry(surface)
            active = np.flatnonzero(status == 'VALID')
            if not len(active):
                break
            o = (positions[active]-t) @ r
            d = directions[active] @ r
            distance = geometry.distance(o, d, channel.wavelength_m)
            with np.errstate(invalid='ignore'):
                hit = o + distance[:, None]*d
            valid = np.isfinite(distance) & (distance > 1e-12) & (distance <= 100.)
            status[active[~valid]] = 'NO_INTERSECTION'
            failed[active[~valid]] = surface.id
            inside = np.linalg.norm(hit[:, :2], axis=1) <= surface.aperture_radius_m
            status[active[valid & ~inside]] = 'CLIPPED'
            failed[active[valid & ~inside]] = surface.id
            chosen = np.flatnonzero(valid & inside)
            if len(chosen):
                ids = active[chosen]
                p = hit[chosen]
                try:
                    residual = np.abs(p[:, 2]-geometry.sag(p[:, 0], p[:, 1]))
                except ValueError:
                    residual = np.full(len(ids), np.inf)
                good = np.isfinite(residual) & (residual <= 1e-10)
                status[ids[~good]] = 'INVALID_GEOMETRY'
                failed[ids[~good]] = surface.id
                chosen, ids, p = chosen[good], ids[good], p[good]
                if len(ids):
                    ray = make_rays(p, d[chosen], channel.wavelength_m)
                    normal = geometry.normals(ray)
                    normal_ok = np.isfinite(normal).all(axis=1) & (np.abs(normal[:, 2]) > 1e-10)
                    ni, nt = surface.medium_before, surface.medium_after
                    if step.reverse_media:
                        ni, nt = nt, ni
                    if surface.interaction == 'REFLECT':
                        ray.reflect(*normal.T)
                    elif surface.interaction == 'REFRACT':
                        ray.refract(*normal.T, materials[ni], materials[nt])
                    outgoing = np.column_stack((ray.L, ray.M, ray.N))
                    good_out = np.isfinite(outgoing).all(axis=1) & normal_ok
                    status[ids[~good_out]] = 'TIR' if surface.interaction == 'REFRACT' else 'INVALID_GEOMETRY'
                    status[ids[~normal_ok]] = 'INVALID_GEOMETRY'
                    failed[ids[~good_out]] = surface.id
                    positions[ids] = p @ r.T + t
                    directions[ids[good_out]] = outgoing[good_out] @ r.T
                    # Kahan求和保留长光程中小残差，单位始终为m。
                    increment = distance[chosen]*materials[ni]-compensation[ids]
                    updated = opl[ids]+increment
                    compensation[ids] = (updated-opl[ids])-increment
                    opl[ids] = updated
                    weights[ids] *= surface.power_transmission
            paths.append(positions.copy())
        weights[status != 'VALID'] = 0.
        detector = next(d for d in model.detectors if d.id == channel.detector_id)
        det_surface = surfaces[detector.surface_id]
        det_r, det_t = frames[det_surface.frame_id]
        local_positions = (positions-det_t) @ det_r
        local_directions = directions @ det_r
        alive = weights > 0
        total = float(weights.sum())
        center = np.average(local_positions[alive, :2], axis=0, weights=weights[alive]).tolist() if total else None
        sample_ids = np.unique(np.linspace(0, len(positions)-1, min(25, len(positions))).astype(int))
        preview = [[[float(v) for v in point] for point in path[sample_ids]] for path in paths]
        summary = {'snapshot_id': model.id, 'channel_id': channel.id, 'engine_version': 'optiland-'+version('optiland'),
                   'origin': model.origin, 'assessment': 'INCONCLUSIVE', 'reference_frame_id': det_surface.frame_id,
                   'input_power_w': source.power_w, 'sampled_input_power_w': float(input_weights.sum()),
                   'received_power_w': total, 'transmission': total/source.power_w,
                   'source_window_loss_w': max(0., source.power_w-float(input_weights.sum())),
                   'centroid_m': center, 'ray_status_counts': {str(s): int(np.count_nonzero(status == s)) for s in np.unique(status)},
                   'first_failure_surfaces': {str(s): int(np.count_nonzero(failed == s)) for s in np.unique(failed) if s},
                   'ray_preview_m': preview, 'preview_only': True, 'samples': samples,
                   'diagnostics': ['标量、显式透射率与常折射率波段模型；未含自动镀膜/Jones链和实物资格']}
        arrays = {'ray_positions_m': positions, 'ray_directions': directions, 'opl_m': opl,
                  'ray_power_w': weights, 'ray_valid': (status == 'VALID').astype(float)}
        state = dict(source=source, channel=channel, dx=dx, axis=axis, xx=xx, yy=yy, positions=local_positions,
                     directions=local_directions, weights=weights, input_weights=input_weights, opl=opl,
                     valid=status == 'VALID', detector=det_surface,
                     source_index=materials[source.medium_id],
                     has_caustic=segment_caustics(paths, status == 'VALID', samples, dx),
                     output_index=materials[det_surface.medium_after])
        return summary, arrays, state

    def jacobian(self, model, channel_id, patch, step=1e-7):
        # 明确返回失败列，截光/无功率时不能以零导数替代。
        from axiraylab.optical_contracts import FramePatch
        estimates = []
        for h in (step, step/2, step*2):
            centers = []
            for sign in (-1, 1):
                delta = FramePatch(frame_id=patch.frame_id,
                    translation_local_m=tuple(sign*h*x for x in patch.translation_local_m),
                    rotation_local_rad=tuple(sign*h*x for x in patch.rotation_local_rad))
                result, _, _ = self.trace(patched_frame(model, delta), channel_id, 16)
                if result['centroid_m'] is None or set(result['ray_status_counts']) != {'VALID'}:
                    return {'status': 'INVALID', 'derivative': None, 'step': step}
                centers.append(np.asarray(result['centroid_m']))
            estimates.append((centers[1]-centers[0])/(2*h))
        relative = max(np.linalg.norm(e-estimates[0]) for e in estimates[1:])/max(np.linalg.norm(estimates[0]), 1e-15)
        return {'status': 'VALID' if relative < .01 else 'UNSTABLE', 'derivative': estimates[0].tolist(),
                'step': step, 'relative_difference': float(relative)}
