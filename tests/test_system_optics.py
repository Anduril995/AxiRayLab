import math

import numpy as np
import pytest

from axiraylab.adapters.system_optics import SurfaceGeometry, SystemEngine, frame_transforms, patched_frame
from axiraylab.optical_contracts import FramePatch, OpticalSystem
from axiraylab.system_examples import reference_system


def changed(system, edit):
    data = system.model_dump(mode='python')
    edit(data)
    return OpticalSystem.model_validate(data)


@pytest.mark.parametrize('error', ['cycle', 'missing-parent', 'duplicate', 'media', 'wavelength', 'ownership'])
def test_reject_invalid_neutral_references(error):
    data = reference_system().model_dump(mode='python')
    if error == 'cycle':
        data['frames'][0]['parent_id'] = 'SOURCE_FRAME'
    elif error == 'missing-parent':
        data['frames'][1]['parent_id'] = 'MISSING'
    elif error == 'duplicate':
        data['surfaces'][1]['id'] = 'AP1'
    elif error == 'media':
        data['surfaces'][0]['medium_before'] = 'UNKNOWN'
    elif error == 'wavelength':
        data['channels'][0]['wavelength_m'] = 3e-6
    else:
        data['elements'][0]['surface_ids'] = ('AP2',)
    with pytest.raises(ValueError):
        OpticalSystem.model_validate(data)


def test_parent_rotation_and_local_pivot():
    system = reference_system()
    system = changed(system, lambda d: d['frames'][0].update(pivot_local_m=(.01, 0., 0.)))
    candidate = patched_frame(system, FramePatch(frame_id='BASE', rotation_local_rad=(0., math.pi/2, 0.)))
    r, t = frame_transforms(candidate)['DET_FRAME']
    assert np.allclose(t, [.21, 0., .01], atol=1e-14)
    assert np.allclose(r @ [0., 0., 1.], [1., 0., 0.], atol=1e-14)
    assert system.frames[0].quaternion_wxyz == (1., 0., 0., 0.)


def test_opl_aperture_and_power_weights():
    engine = SystemEngine()
    result, arrays, _ = engine.trace(reference_system(), 'CH1550', 32)
    assert result['received_power_w'] == pytest.approx(1., abs=1e-12)
    assert np.allclose(arrays['opl_m'], .2, atol=1e-14)
    model = changed(reference_system(), lambda d: d['surfaces'][0].update(aperture_radius_m=.001, power_transmission=.8))
    result, arrays, _ = engine.trace(model, 'CH1550', 128)
    assert result['received_power_w'] == pytest.approx(.8*(1-math.exp(-2)), abs=.003)
    assert result['ray_status_counts']['CLIPPED'] > 0
    assert np.all(arrays['ray_power_w'][arrays['ray_valid'] == 0] == 0)
    assert result['first_failure_surfaces']['AP1'] > 0


def test_sphere_and_asphere_against_independent_sag():
    from axiraylab.optical_contracts import Surface
    for kind, k, coefficients in [('SPHERE', 0., ()), ('CONIC', -1., ()), ('EVEN_ASPHERE', -.5, (2e4,))]:
        surface = Surface(id='S', frame_id='F', geometry=kind, curvature_per_m=10., conic=k,
                          even_coefficients=coefficients, aperture_radius_m=.01, interaction='PASS',
                          medium_before='AIR', medium_after='AIR')
        geometry = SurfaceGeometry(surface)
        x = .002
        expected = 10*x*x/(1+math.sqrt(1-(1+k)*100*x*x)) + (coefficients[0]*x**4 if coefficients else 0.)
        distance = geometry.distance(np.array([[x, 0., -.02]]), np.array([[0., 0., 1.]]), 1.55e-6)[0]
        assert distance == pytest.approx(.02+expected, abs=1e-12)
        from axiraylab.adapters.system_optics import make_rays
        normal = geometry.normals(make_rays(np.array([[x, 0., expected]]), np.array([[0., 0., 1.]]), 1.55e-6))[0]
        slope = 10*x/math.sqrt(1-(1+k)*100*x*x)+(4*coefficients[0]*x**3 if coefficients else 0.)
        assert abs(normal[0]/normal[2]) == pytest.approx(slope, rel=1e-10)


def refracting_system(angle, reverse=False):
    data = reference_system().model_dump(mode='python')
    material = dict(data['materials'][0], id='GLASS', refractive_index=1.5)
    data['materials'] = (*data['materials'], material)
    data['sources'][0].update(direction=(math.sin(angle), 0., math.cos(angle)),
                              medium_id='GLASS' if reverse else 'VACUUM', half_width_m=.001, waist_radius_m=.0003)
    data['surfaces'][0].update(interaction='REFRACT', medium_after='GLASS', aperture_radius_m=1.)
    if reverse:
        data['channels'][0]['ordered_interactions'][0]['reverse_media'] = True
    final = 'VACUUM' if reverse else 'GLASS'
    for s in data['surfaces'][1:]:
        s.update(medium_before=final, medium_after=final, aperture_radius_m=1.)
    return OpticalSystem.model_validate(data)


def test_snell_reverse_and_tir():
    engine = SystemEngine()
    for reverse in (False, True):
        result, arrays, _ = engine.trace(refracting_system(.2, reverse), 'CH1550', 16)
        expected = math.sin(.2)*(1.5 if reverse else 1/1.5)
        assert arrays['ray_directions'][0, 0] == pytest.approx(expected, abs=1e-13)
        assert result['ray_status_counts'] == {'VALID': 256}
    result, arrays, _ = engine.trace(refracting_system(1., True), 'CH1550', 16)
    assert result['ray_status_counts'] == {'TIR': 256}
    assert result['received_power_w'] == 0
    assert result['centroid_m'] is None


def test_complete_grid_and_outside_domain():
    from axiraylab.optical_contracts import GridSag, Surface
    axis = np.linspace(-.01, .01, 5)
    xx, yy = np.meshgrid(axis, axis)
    grid = GridSag(x_m=tuple(axis), y_m=tuple(axis), sag_m=tuple(map(tuple, .2*xx+.1*yy)),
                   valid=tuple(tuple(True for _ in axis) for _ in axis))
    surface = Surface(id='S', frame_id='F', geometry='GRID_SAG', grid=grid, aperture_radius_m=.009,
                      interaction='PASS', medium_before='AIR', medium_after='AIR')
    geometry = SurfaceGeometry(surface)
    assert geometry.sag(.002, .003) == pytest.approx(.0007, abs=1e-15)
    with pytest.raises(ValueError, match='E_GRID_DOMAIN'):
        geometry.sag(.02, 0.)
    data = grid.model_dump(mode='python')
    data['valid'] = ((False,)*5,)*5
    with pytest.raises(ValueError, match='E_GRID_MASK'):
        GridSag.model_validate(data)


def test_shared_channel_surface_and_sensitivity():
    system = reference_system()
    data = system.model_dump(mode='python')
    data['channels'] = (*data['channels'], dict(data['channels'][0], id='CH1545', wavelength_m=1.545e-6))
    system = OpticalSystem.model_validate(data)
    assert len(system.surfaces) == 3
    patch = FramePatch(frame_id='SOURCE_FRAME', translation_local_m=(1., 0., 0.))
    derivative = SystemEngine().jacobian(system, 'CH1545', patch)
    assert derivative['status'] == 'VALID'
    assert derivative['derivative'][0] == pytest.approx(1., abs=1e-8)


def test_thick_spherical_lens_paraxial_reference_and_caustic():
    data = reference_system().model_dump(mode='python')
    data['materials'] = (*data['materials'], dict(data['materials'][0], id='GLASS', refractive_index=1.5))
    data['surfaces'][0].update(geometry='SPHERE', curvature_per_m=10., interaction='REFRACT', medium_after='GLASS')
    data['surfaces'][1].update(geometry='SPHERE', curvature_per_m=-10., interaction='REFRACT', medium_before='GLASS')
    data['frames'][3]['translation_m'] = (0., 0., .055)
    data['sources'][0].update(half_width_m=.0001, waist_radius_m=.00004)
    system = OpticalSystem.model_validate(data)
    result, arrays, state = SystemEngine().trace(system, 'CH1550', 16)
    assert result['ray_status_counts'] == {'VALID': 256}
    x0 = state['xx'].ravel()
    theta1 = -(1.5-1)/1.5*10*x0
    x1 = x0+.005*theta1
    theta2 = 1.5*theta1-(1-1.5)*(-10)*x1
    expected = x1+.145*theta2
    assert np.allclose(arrays['ray_positions_m'][:, 0], expected, atol=2e-10)
    assert state['has_caustic']


def test_fold_mirror_full_frames_and_wave_mapping():
    from axiraylab.adapters.wave import propagate
    from axiraylab.optical_contracts import SystemAnalysis
    data = reference_system().model_dump(mode='python')
    data['surfaces'][0]['interaction'] = 'REFLECT'
    # 45度入射的镜面足迹伸长，完整矩形采样需覆盖其对角尺寸。
    data['surfaces'][0]['aperture_radius_m'] = .01
    data['frames'][2]['quaternion_wxyz'] = (math.cos(math.pi/8), 0., -math.sin(math.pi/8), 0.)
    for index, x in ((3, .05), (4, .2)):
        data['frames'][index].update(translation_m=(x, 0., .05),
                                     quaternion_wxyz=(math.sqrt(.5), 0., math.sqrt(.5), 0.))
    result, arrays, state = SystemEngine().trace(OpticalSystem.model_validate(data), 'CH1550', 32)
    assert result['ray_status_counts'] == {'VALID': 1024}
    assert np.allclose(arrays['ray_directions'], [1., 0., 0.], atol=1e-14)
    assert np.allclose(arrays['opl_m'], .25, atol=1e-14)
    wave, _ = propagate(state, SystemAnalysis(channel_id='CH1550'))
    assert wave['mode_coupling'] == pytest.approx(1., abs=1e-10)
