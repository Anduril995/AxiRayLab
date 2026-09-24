"""单张空间载频干涉重建；频率单位为cycle/pixel，波前单位为m。"""
import hashlib
import io
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

from axiraylab.algorithm_library import execution_chain
from axiraylab.compute.algorithm_steps import PREPROCESS, UNWRAP


def read_image(raw):
    if len(raw) > 32*1024*1024:
        raise ValueError('E_IMAGE_SIZE: 图片须小于32MiB')
    with Image.open(io.BytesIO(raw)) as image:
        if image.format not in ('PNG', 'TIFF') or image.mode not in ('L', 'I;16', 'I;16L', 'I;16B', 'I', 'F'):
            raise ValueError('E_IMAGE_FORMAT: 请选择灰度PNG/TIFF原始强度图')
        if getattr(image, 'n_frames', 1) != 1 or min(image.size) < 64 or max(image.size) > 2048:
            raise ValueError('E_IMAGE_SHAPE: 单帧宽高范围64—2048像素')
        original = np.asarray(image)
        if np.issubdtype(original.dtype, np.integer):
            maximum = np.iinfo(original.dtype).max
            if np.mean(original == maximum) > .01:
                raise ValueError('E_SATURATION: 超过1%像素饱和，请重新曝光')
        array = original.astype(np.float64)
    if not np.isfinite(array).all() or array.min() < 0 or np.ptp(array) <= 0:
        raise ValueError('E_IMAGE_SIGNAL: 强度无变化、含负值或非有限值')
    return array


def example_image():
    """解析OPD生成独立强度图，读取与重建不依赖真值数组。"""
    y, x = np.mgrid[:256, :256]
    xn, yn = (x-127.5)/83.2, (y-127.5)/83.2
    opd = 70e-9*(2*(xn*xn+yn*yn)-1)+35e-9*(xn*xn-yn*yn)
    intensity = 30000+22000*np.cos(2*np.pi*(.125*x+.0625*y+opd/632.8e-9))
    stream = io.BytesIO()
    Image.fromarray(intensity.round().astype(np.uint16)).save(stream, format='PNG')
    return stream.getvalue()


def reconstruct(image, settings, progress=lambda stage: None):
    if settings.roi:
        x, y, width, height = settings.roi
        if x+width > image.shape[1] or y+height > image.shape[0]:
            raise ValueError('E_ROI: ROI超出图片')
        image = image[y:y+height, x:x+width]
    ny, nx = image.shape
    original = image.copy()
    progress('预处理：'+settings.pipeline.preprocess)
    image = PREPROCESS[settings.pipeline.preprocess](image, settings.pipeline.gaussian_sigma_px)
    y, x = np.mgrid[:ny, :nx]
    radius = min(nx, ny)*settings.aperture_fraction/2
    xn, yn = (x-(nx-1)/2)/radius, (y-(ny-1)/2)/radius
    mask = xn*xn+yn*yn <= 1
    if np.ptp(image[mask])/max(float(np.mean(image[mask])), 1e-30) < .02:
        raise ValueError('E_CONTRAST: 条纹强度变化不足平均强度的2%')
    progress('频谱与载频侧带')
    normalized = (image-image.mean())/np.ptp(image)
    spectrum = np.fft.fftshift(np.fft.fft2(normalized*np.outer(np.hanning(ny), np.hanning(nx))))
    fy, fx = np.meshgrid(np.fft.fftshift(np.fft.fftfreq(ny)),
                         np.fft.fftshift(np.fft.fftfreq(nx)), indexing='ij')
    distance = np.hypot(fx-settings.carrier_x, fy-settings.carrier_y)
    window = np.where(distance < settings.bandwidth,
                      .5+.5*np.cos(np.pi*np.minimum(distance/settings.bandwidth, 1)), 0)
    selected = spectrum*window
    if np.sum(abs(selected)**2) < .01*np.sum(abs(spectrum)**2):
        raise ValueError('E_SIDEBAND: 所选侧带能量不足，请检查载频和带宽')
    field = np.fft.ifft2(np.fft.ifftshift(selected))*np.exp(
        -2j*np.pi*(settings.carrier_x*x+settings.carrier_y*y))
    amplitude = abs(field)
    if np.percentile(amplitude[mask], 5) < .03 or np.min(amplitude[mask]) < .1*np.median(amplitude[mask]):
        raise ValueError('E_CONTRAST: 有效口径内条纹对比度不足或存在断开区域')
    progress('相位解包与质量检查')
    wrapped = np.angle(field)*settings.phase_sign
    # 首版限定连续圆口径与平滑相位，两种积分顺序一致才接受结果。
    phase = UNWRAP[settings.pipeline.phase](wrapped)
    alternative = UNWRAP['unwrap-yx' if settings.pipeline.phase == 'unwrap-xy' else 'unwrap-xy'](wrapped)
    delta = phase[mask]-alternative[mask]
    if np.ptp(delta) > 1e-5:
        raise ValueError('E_UNWRAP: 两向解包不一致，请缩小口径或补充相移测量')
    gradients = np.hypot(*np.gradient(phase))
    if np.max(gradients[mask]) > np.pi/2:
        raise ValueError('E_PHASE_SAMPLING: 相位梯度过大，无法可靠解包')
    phase -= np.mean(phase[mask])
    opd = phase*settings.wavelength_m/(2*np.pi)
    progress('波前指标与低阶像差')
    r2 = xn*xn+yn*yn
    basis = [np.ones_like(xn), 2*xn, 2*yn, np.sqrt(3)*(2*r2-1),
             np.sqrt(6)*2*xn*yn, np.sqrt(6)*(xn*xn-yn*yn)]
    names = ['活塞', 'X倾斜', 'Y倾斜', '离焦', '斜向像散', '正向像散']
    design = np.stack([b[mask] for b in basis], axis=1)
    coeff, _, rank, singular = np.linalg.lstsq(design, opd[mask], rcond=None)
    if rank != 6 or singular[0]/singular[-1] > 100:
        raise ValueError('E_FIT_RANK')
    fitted = sum(c*b for c, b in zip(coeff, basis))
    corrected = opd-coeff[0]
    if settings.remove_tilt:
        corrected = corrected-coeff[1]*basis[1]-coeff[2]*basis[2]
    residual = opd-fitted
    def metrics(values):
        z = values[mask]
        return {'pv_m': float(np.ptp(z)), 'rms_m': float(np.sqrt(np.mean(z*z)))}
    high_frequency = normalized-gaussian_filter(normalized, .6)
    quality = {'sideband_energy_fraction': float(np.sum(abs(selected)**2)/np.sum(abs(spectrum)**2)),
               'min_modulation': float(amplitude[mask].min()),
               'high_frequency_rms': float(np.std(high_frequency[mask])),
               'valid_pixels': int(mask.sum()), 'unwrap_order_difference_rad': float(np.ptp(delta))}
    dominant = names[3+int(np.argmax(abs(coeff[3:])))]
    summary = {'schema_version': '1.0', 'backend_id': 'fft-carrier', 'backend_version': '1.0',
               'algorithms': [step.model_dump(mode='json') for step in execution_chain(settings)],
               'settings': settings.model_dump(mode='json'), 'raw_metrics': metrics(opd),
               'metrics': metrics(corrected), 'residual_metrics': metrics(residual), 'quality': quality,
               'zernike': [{'name': n, 'value_m': float(c)} for n, c in zip(names, coeff)],
               'basis': '实圆口径归一化：1,2x,2y,sqrt(3)(2r²-1),sqrt(6)2xy,sqrt(6)(x²-y²)',
               'assessment': 'INCONCLUSIVE', 'reference': settings.reference,
               'suggestions': [f'低阶拟合中{dominant}分量最大，建议优先核查对应的焦面/对准与参考波设置。',
                   '更改载频和滤波带宽后复算，检查主要像差与RMS是否稳定；保留同口径复测记录。',
                   '加工去除量需要被测件反射/透射、单双程、入射角与工艺响应；当前结果用于波前分析与调整方向。']}
    arrays = {'intensity': original, 'spectrum': np.log1p(abs(spectrum)),
              'sideband': np.log1p(abs(selected)), 'wrapped_rad': wrapped,
              'phase_rad': phase, 'opd_m': opd, 'corrected_m': corrected, 'residual_m': residual,
              'mask': mask.astype(float)}
    return summary, {name: np.where(mask, value, 0) if name.endswith(('_rad', '_m')) else value
                     for name, value in arrays.items()}


def execute(request, cancelled):
    directory = Path(request.output_directory)
    stage_index = 0
    def progress(stage):
        nonlocal stage_index
        if cancelled.is_set():
            raise ValueError('E_CANCELLED')
        temporary = directory/'stage.tmp'
        temporary.write_text(stage, encoding='utf-8')
        stage_index += 1
        temporary.replace(directory/f'{stage_index:03d}.stage')
    progress('读取原始强度图')
    raw = Path(request.image_path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != request.image_sha256:
        raise ValueError('E_IMAGE_HASH')
    summary, arrays = reconstruct(read_image(raw), request.settings, progress)
    progress('保存计算资源')
    entries = {}
    for name, array in arrays.items():
        path = directory/(name+'.npy')
        np.save(path, array.astype('<f8'), allow_pickle=False)
        entries[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    summary.update(origin=request.origin, image_sha256=request.image_sha256)
    (directory/'summary.json').write_text(json.dumps(summary, ensure_ascii=False), encoding='utf-8')
    return {'summary': summary, 'arrays': entries}
