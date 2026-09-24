import math

import numpy as np
import pytest

from axiraylab.adapters.system_optics import SystemEngine, segment_caustics
from axiraylab.adapters.wave import propagate
from axiraylab.optical_contracts import SystemAnalysis
from axiraylab.system_examples import reference_system


def evaluate(samples=32, **kwargs):
    _, _, state = SystemEngine().trace(reference_system(), 'CH1550', samples)
    return propagate(state, SystemAnalysis(channel_id='CH1550', samples=samples, **kwargs))


def test_parseval_gaussian_shift_tilt_and_units():
    wavelength, waist = 1.55e-6, .001
    for offset, tilt in [(.0002, 0.), (0., .0001)]:
        result, arrays = evaluate(64, mode_offset_m=(offset, 0.), mode_tilt_rad=(tilt, 0.))
        expected = math.exp(-(offset/waist)**2-(math.pi*waist*tilt/wavelength)**2)
        assert result['mode_coupling'] == pytest.approx(expected, abs=1e-10)
        assert result['far_power_w'] == pytest.approx(result['pupil_power_w'], abs=1e-12)
        assert np.sum(np.abs(arrays['far_field'])**2)*result['theta_step_rad']**2 == pytest.approx(result['far_power_w'], abs=1e-12)
        assert arrays['pupil_field'].dtype == np.complex128
        assert result['centroid_rad'] == pytest.approx([0., 0.], abs=1e-12)


def test_sampling_padding_and_fresnel_gaussian():
    low, _ = evaluate(32, padding=1)
    high, _ = evaluate(64, padding=4)
    assert low['pupil_power_w'] == pytest.approx(high['pupil_power_w'], abs=1e-12)
    assert high['theta_step_rad'] == pytest.approx(low['theta_step_rad']/4)
    result, arrays = evaluate(64, fresnel_distance_m=.5)
    dx = result['pupil_dx_m']
    axis = (np.arange(64)-(64-1)/2)*dx
    xx, yy = np.meshgrid(axis, axis)
    intensity = np.abs(arrays['received_field'])**2
    measured_w2 = 2*np.sum(intensity*(xx*xx+yy*yy))/np.sum(intensity)
    expected_w2 = .001**2*(1+(.5*1.55e-6/(math.pi*.001**2))**2)
    assert measured_w2 == pytest.approx(expected_w2, rel=1e-7)
    assert result['received_plane_power_w'] == pytest.approx(result['pupil_power_w'], abs=1e-12)


def test_reject_small_window_large_angle_and_caustic():
    with pytest.raises(ValueError, match='E_SAMPLING'):
        evaluate(32, output_half_width_m=.0005)
    with pytest.raises(ValueError, match='E_PROPAGATION_DOMAIN'):
        evaluate(32, mode_tilt_rad=(.1, 0.))
    with pytest.raises(ValueError, match='E_SAMPLING'):
        evaluate(32, mode_offset_m=(.004, 0.))
    n = 16
    x, y = np.meshgrid(np.linspace(-.01, .01, n), np.linspace(-.01, .01, n))
    begin = np.column_stack((x.ravel(), y.ravel(), np.zeros(n*n)))
    end = np.column_stack((-x.ravel(), -y.ravel(), np.ones(n*n)))
    assert segment_caustics([begin, end], np.ones(n*n, dtype=bool), n, .02/(n-1))
    _, _, state = SystemEngine().trace(reference_system(), 'CH1550', 32)
    state['has_caustic'] = True
    with pytest.raises(ValueError, match='E_PROPAGATION_DOMAIN'):
        propagate(state, SystemAnalysis(channel_id='CH1550'))
