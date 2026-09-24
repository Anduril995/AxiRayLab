"""固定输出平面的单值瞳映射与Prysm标量传播；域外不返回合格指标。"""
from importlib.metadata import version

import numpy as np
from scipy.interpolate import LinearNDInterpolator
from scipy.ndimage import binary_erosion
from scipy.spatial import Delaunay


def propagate(state, analysis):
    from prysm.propagation import Wavefront, focus
    n = analysis.samples
    wavelength = state['channel'].wavelength_m
    source = state['source']
    if state['dx'] > source.waist_radius_m/2 or 2*analysis.output_half_width_m/n > min(source.waist_radius_m, analysis.mode_radius_m)/2:
        raise ValueError('E_SAMPLING: 高斯场/模式半径至少需要两个实际采样间隔')
    valid = state['valid'].reshape(n, n)
    if state['has_caustic']:
        raise ValueError('E_PROPAGATION_DOMAIN: 光路穿越焦散，几何出瞳重建不可用')
    direction = state['directions'].reshape(n, n, 3)
    if state['output_index'] != 1. or abs(source.direction[2]) < .99875:
        raise ValueError('E_PROPAGATION_DOMAIN: 仅支持真空输出及近轴源')
    if not valid.any() or np.any(direction[valid, 2] < .99875):
        raise ValueError('E_PROPAGATION_DOMAIN: 无有效出瞳或传播倾角超过0.05rad')
    output = state['positions'].reshape(n, n, 3)
    dx = state['dx']
    xy = output[:, :, :2]
    x_y, x_x = np.gradient(xy[:, :, 0], dx, dx)
    y_y, y_x = np.gradient(xy[:, :, 1], dx, dx)
    determinant = x_x*y_y-x_y*y_x
    interior = binary_erosion(valid, border_value=1)
    jac = determinant[interior]
    if len(jac) < 16 or np.any(np.abs(jac) < 1e-8) or (np.any(jac > 0) and np.any(jac < 0)):
        raise ValueError('E_PROPAGATION_DOMAIN: 焦散、映射折叠或有效采样不足')
    positions = xy[interior]
    transmission = np.divide(state['weights'], state['input_weights'],
                             out=np.zeros_like(state['weights']), where=state['input_weights'] > 0).reshape(n, n)
    amplitude = np.sqrt(source.power_w*2/(np.pi*source.waist_radius_m**2)) * np.exp(
        -(state['xx']**2+state['yy']**2)/source.waist_radius_m**2)
    amplitude *= np.sqrt(transmission/np.maximum(np.abs(determinant), 1e-300))
    # 固定源平面相位与真实OPL相加，仅去公共活塞，保留倾斜与离焦。
    opd = state['opl'].reshape(n, n) + state['source_index']*(
        source.direction[0]*state['xx']+source.direction[1]*state['yy'])
    reference = float(opd[n//2, n//2]) if interior[n//2, n//2] else float(opd[interior][0])
    opd = opd-reference
    spacing = 2*analysis.output_half_width_m/n
    axis = (np.arange(n)-(n-1)/2)*spacing
    xx, yy = np.meshgrid(axis, axis)
    coordinates = np.column_stack((xx.ravel(), yy.ravel()))
    tri = Delaunay(positions)
    # 不跨越输入采样中的空洞搭桥；被遮挡区域不补成有光场。
    source_xy = np.column_stack((state['xx'][interior], state['yy'][interior]))
    vertices = source_xy[tri.simplices]
    admissible = np.max(np.linalg.norm(vertices-np.roll(vertices, 1, axis=1), axis=2), axis=1) <= dx*1.5
    simplex = tri.find_simplex(coordinates)
    mask = simplex >= 0
    mask[mask] &= admissible[simplex[mask]]
    mapped_amp = LinearNDInterpolator(tri, amplitude[interior], fill_value=0.)(coordinates)
    mapped_opd = LinearNDInterpolator(tri, opd[interior], fill_value=0.)(coordinates)
    mapped_amp[~mask] = 0.
    mapped_opd[~mask] = 0.
    mapped_amp = mapped_amp.reshape(n, n)
    mapped_opd = mapped_opd.reshape(n, n)
    # 相邻采样相位不允许达到Nyquist；增加padding无法修复输入欠采样。
    for derivative in np.gradient(mapped_opd, spacing):
        if np.any(np.abs(derivative[mask.reshape(n, n)])*spacing > wavelength/4):
            raise ValueError('E_SAMPLING: OPD相邻采样超过lambda/4，请增加真实瞳采样')
    wf = Wavefront.from_amp_and_phase(mapped_amp, mapped_opd*1e9, wavelength*1e6, spacing*1e3)
    field = np.asarray(wf.data, dtype=np.complex128)
    pupil_power = float(np.sum(np.abs(field)**2)*spacing**2)
    ray_power = float(state['weights'].sum())
    mapping_error = abs(pupil_power-ray_power)/max(ray_power, 1e-300)
    if mapping_error > .05:
        raise ValueError('E_SAMPLING: 瞳映射/视场能量差超过5%，请调整采样或固定视场')
    # Prysm focus使用正交归一FFT；乘N*dx²恢复连续傅里叶积分尺度。
    fourier = focus(field, analysis.padding) * (n*analysis.padding)*spacing**2
    frequency_step = 1/(n*analysis.padding*spacing)
    far_power = float(np.sum(np.abs(fourier)**2)*frequency_step**2)
    if abs(far_power-pupil_power) > max(1e-12, pupil_power*1e-10):
        raise ValueError('E_POWER_CONSERVATION')
    count = fourier.shape[0]
    theta = np.fft.fftshift(np.fft.fftfreq(count, spacing))*wavelength
    if float(np.max(np.abs(theta))) > .05:
        raise ValueError('E_PROPAGATION_DOMAIN: 角视场超过近轴域')
    intensity = np.abs(fourier)**2/wavelength**2
    theta_x, theta_y = np.meshgrid(theta, theta)
    normalization = float(intensity.sum())
    centroid = [float(np.sum(intensity*t)/normalization) for t in (theta_x, theta_y)]
    peak = np.unravel_index(np.argmax(intensity), intensity.shape)
    edge = np.zeros_like(intensity, dtype=bool)
    edge[:2] = edge[-2:] = True
    edge[:, :2] = edge[:, -2:] = True
    edge_fraction = float(intensity[edge].sum()/normalization)
    if edge_fraction > .01:
        raise ValueError('E_SAMPLING: 远场边缘能量超过1%，存在混叠风险')
    received = field
    if analysis.fresnel_distance_m:
        # Prysm自由传播采用mm/um；保留固定采样，另验传播后边缘能量。
        received = np.asarray(wf.free_space(analysis.fresnel_distance_m*1e3, Q=1).data, dtype=np.complex128)
    received_power = float(np.sum(np.abs(received)**2)*spacing**2)
    receiving_edge = np.zeros((n, n), dtype=bool)
    receiving_edge[:2] = receiving_edge[-2:] = True
    receiving_edge[:, :2] = receiving_edge[:, -2:] = True
    receiving_edge_fraction = float(np.sum(np.abs(received[receiving_edge])**2)*spacing**2/max(received_power, 1e-300))
    if receiving_edge_fraction > .01:
        raise ValueError('E_SAMPLING: 接收平面场触及视场边缘')
    mx, my = analysis.mode_offset_m
    tx, ty = analysis.mode_tilt_rad
    if abs(tx) > .05 or abs(ty) > .05:
        raise ValueError('E_PROPAGATION_DOMAIN: 模式倾角超限')
    if max(abs(tx), abs(ty))*spacing > wavelength/4:
        raise ValueError('E_SAMPLING: 模式相位欠采样')
    mode = np.exp(-((xx-mx)**2+(yy-my)**2)/analysis.mode_radius_m**2).astype(np.complex128)
    mode *= np.exp(2j*np.pi*(tx*xx+ty*yy)/wavelength)
    mode_power = float(np.sum(np.abs(mode)**2)*spacing**2)
    full_mode_power = np.pi*analysis.mode_radius_m**2/2
    if abs(mode_power-full_mode_power)/full_mode_power > .01:
        raise ValueError('E_SAMPLING: 目标模式的截断/离散功率误差超过1%')
    if mode_power <= 1e-300 or pupil_power <= 1e-300:
        raise ValueError('E_PROPAGATION_DOMAIN: 无可归一化光场')
    coupling = float(abs(np.sum(received*np.conj(mode))*spacing**2)**2/(received_power*mode_power))
    if coupling < -1e-12 or coupling > 1+1e-12:
        raise ValueError('E_COUPLING_NORMALIZATION')
    coupling = min(1., max(0., coupling))
    stride = max(1, count//32)
    radii = np.hypot(theta_x, theta_y).ravel()
    order = np.argsort(radii)
    enclosed = np.cumsum(intensity.ravel()[order])/normalization
    # 不把任意非高斯图案拟合成1/e²半角，提供固定原点包围能量半径。
    summary = {'engine_version': 'prysm-'+version('prysm'), 'assessment': 'INCONCLUSIVE',
               'propagation_model': 'GEOMETRIC_EXIT_PUPIL_THEN_SCALAR_DIFFRACTION',
               'reference_frame_id': state['detector'].frame_id, 'removed_modes': ['PISTON_ONLY'],
               'opd_reference_m': reference, 'pupil_power_w': pupil_power, 'far_power_w': far_power,
               'received_plane_power_w': received_power, 'mapping_relative_power_error': mapping_error,
               'far_edge_fraction': edge_fraction, 'receiving_edge_fraction': receiving_edge_fraction,
               'mode_coupling': coupling, 'coupled_power_w': received_power*coupling,
               'centroid_rad': centroid, 'peak_rad': [float(theta[peak[1]]), float(theta[peak[0]])],
               'encircled_80_radius_rad': float(radii[order][np.searchsorted(enclosed, .8)]),
               'gaussian_half_angle_rad': None, 'gaussian_half_angle_status': 'NOT_FITTED',
               'samples': n, 'padding': analysis.padding, 'pupil_dx_m': spacing,
               'theta_step_rad': wavelength*frequency_step, 'fresnel_distance_m': analysis.fresnel_distance_m,
               'far_preview': (intensity[::stride, ::stride]/float(intensity.max())).tolist(),
               'preview_theta_rad': theta[::stride].tolist(), 'preview_only': True,
               'diagnostics': ['单一批准标量偏振；固定输出平面；5%映射门槛为数值域检查，非产品质量阈值',
                               '面间使用几何eikonal重建出瞳；未模拟逐光学面间衍射；随后执行指定平面Fresnel/远场传播']}
    arrays = {'pupil_field': field, 'opd_m': mapped_opd, 'pupil_mask': mask.reshape(n, n).astype(float),
              'far_field': fourier/wavelength, 'theta_rad': theta, 'received_field': received}
    return summary, arrays
