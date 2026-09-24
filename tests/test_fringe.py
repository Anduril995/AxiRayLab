import asyncio
import io
import sys

import numpy as np
import pytest
from PIL import Image

from axiraylab.backend_contracts import BackendUpdate, FringeSettings
from axiraylab.backends import BackendStore, builtin_registry
from axiraylab.client import Client
from axiraylab.compute.fringe import example_image, read_image, reconstruct
from axiraylab.config import UserPaths


@pytest.mark.parametrize('noise', [0, .003])
def test_independent_analytic_wavefront(noise):
    y, x = np.mgrid[:256, :256]
    xn, yn = (x-127.5)/83.2, (y-127.5)/83.2
    truth = 70e-9*(2*(xn*xn+yn*yn)-1)+35e-9*(xn*xn-yn*yn)
    image = .5+.35*np.cos(2*np.pi*(32*x/256+16*y/256+truth/632.8e-9))
    image += np.random.default_rng(123).normal(0, noise, image.shape)
    summary, arrays = reconstruct(image, FringeSettings())
    mask = arrays['mask'] > 0
    truth = truth[mask]-truth[mask].mean()
    assert np.sqrt(np.mean((arrays['corrected_m'][mask]-truth)**2)) < 12e-9
    assert abs(summary['metrics']['pv_m']-np.ptp(truth)) < 30e-9


def test_sign_scale_and_plane():
    image = read_image(example_image())
    result, arrays = reconstruct(image, FringeSettings())
    reverse, flipped = reconstruct(image, FringeSettings(carrier_x=-.125, carrier_y=-.0625, phase_sign=-1))
    assert np.allclose(arrays['corrected_m'], flipped['corrected_m'], atol=1e-15)
    double, _ = reconstruct(image, FringeSettings(wavelength_m=1265.6e-9))
    assert double['metrics']['rms_m'] == pytest.approx(2*result['metrics']['rms_m'])
    y, x = np.mgrid[:256, :256]
    flat, _ = reconstruct(1+.8*np.cos(2*np.pi*(.125*x+.0625*y)), FringeSettings())
    assert flat['metrics']['rms_m'] < 1e-10
    assert reverse['metrics']['rms_m'] == pytest.approx(result['metrics']['rms_m'])


def test_invalid_input_and_carrier():
    with pytest.raises(ValueError, match='E_CARRIER'):
        FringeSettings(carrier_x=0., carrier_y=0.)
    with pytest.raises(ValueError, match='E_CONTRAST'):
        reconstruct(np.ones((256, 256)), FringeSettings())
    with pytest.raises(ValueError, match='E_SIDEBAND'):
        reconstruct(read_image(example_image()), FringeSettings(carrier_x=.3, carrier_y=.1))
    with pytest.raises(ValueError, match='E_ROI'):
        reconstruct(read_image(example_image()), FringeSettings(roi=(250, 250, 64, 64)))
    for mode, array, error in [('RGB', np.zeros((64, 64, 3), dtype=np.uint8), 'E_IMAGE_FORMAT'),
                                ('L', np.full((64, 64), 255, dtype=np.uint8), 'E_SATURATION')]:
        stream = io.BytesIO()
        Image.fromarray(array).save(stream, format='PNG')
        with pytest.raises(ValueError, match=error):
            read_image(stream.getvalue())


def test_backend_config_and_capability(tmp_path):
    registry = builtin_registry()
    store = BackendStore(UserPaths(tmp_path, 'TEST'))
    value = store.save(BackendUpdate(expected_revision=0, disabled=('fft-carrier',)), registry)
    assert BackendStore(UserPaths(tmp_path, 'TEST')).read() == value
    with pytest.raises(ValueError, match='DISABLED'):
        registry.resolve('fft-carrier', 'fringe.solve', value)
    with pytest.raises(ValueError, match='CAPABILITY'):
        registry.resolve('online-api', 'fringe.solve', value)
    with pytest.raises(ValueError, match='REVISION'):
        store.save(BackendUpdate(expected_revision=0), registry)
    with pytest.raises(ValueError, match='DUPLICATE'):
        registry.register(*registry.adapters['fft-carrier'])


def test_service_compute_reopen_and_permissions(tmp_path, monkeypatch):
    monkeypatch.setenv('AXIRAYLAB_DATA_DIR', str(tmp_path/'userdata'))
    project = str(tmp_path/'project')
    with Client() as client:
        context = client.call('project.create', {'path': project})
        image = client.call('fringe.example')
        revision = context['project']['active_revision']
        job = client.call('fringe.solve', {'image_ref': image['image_ref']}, revision)
        finished = client.wait_job(job['job_id'])
        assert finished['state'] == 'SUCCEEDED', finished
        ref = finished['result']
        view = client.call('fringe.view', {'result_ref': ref})
        assert view['calculation']['origin'] == 'REFERENCE_EXAMPLE'
        assert len(view['previews']) == 9
        client.call('project.save')
        client.call('backend.save', {'expected_revision': 0, 'disabled': ['fft-carrier']})
        with pytest.raises(RuntimeError, match='DISABLED'):
            client.call('fringe.solve', {'image_ref': image['image_ref']}, revision)
    with Client() as client:
        client.call('project.open', {'path': project})
        assert client.call('fringe.history')['results'][0]['ref'] == ref
        assert client.call('fringe.view', {'result_ref': ref}) == view
        assert client.call('backend.list')['config']['disabled'] == ['fft-carrier']


def test_gui_calculation_and_history(qtbot, monkeypatch, tmp_path):
    from axiraylab.gui import Window
    monkeypatch.setenv('AXIRAYLAB_DATA_DIR', str(tmp_path/'userdata'))
    window = Window()
    qtbot.addWidget(window)
    try:
        window.show()
        context = window.client.call('project.create', {'path': str(tmp_path/'project')})
        window.update_context(context)
        panel = window.fringe_panel
        window.tabs.setCurrentIndex(window.fringe_tab_index)
        panel.example()
        qtbot.waitUntil(lambda: panel.image_ref is not None, timeout=15000)
        panel.solve()
        qtbot.waitUntil(lambda: panel.result_ref is not None or panel.status.text().startswith('E_'), timeout=30000)
        assert panel.result_ref is not None, panel.status.text()+' '+window.logs.toPlainText()
        assert 'RMS =' in panel.summary.toPlainText()
        qtbot.waitUntil(lambda: panel.history.count() == 1, timeout=10000)
        ref = panel.result_ref
        panel.result_ref = None
        panel.open_history(panel.history.item(0))
        qtbot.waitUntil(lambda: panel.result_ref == ref, timeout=10000)
        assert panel.images['corrected_m'].image is not None
    finally:
        window.close()


@pytest.mark.parametrize('cancel', [False, True])
def test_fringe_timeout_cancel_cleans_resources(tmp_path, cancel):
    from axiraylab.contracts import Request
    from axiraylab.service import Service
    async def run():
        service = Service(compute_command=[sys.executable, '-c', 'import time; time.sleep(20)'], compute_timeout=.2)
        async def call(name, params=None):
            return await service.dispatch(Request(request_id=name, method=name, params=params or {},
                                                   expected_revision=0).model_dump(mode='json'))
        try:
            await call('project.create', {'path': str(tmp_path/'project')})
            image = await call('fringe.example')
            accepted = await call('fringe.solve', {'image_ref': image['image_ref']})
            if cancel:
                service.cancelled.add(accepted['job_id'])
            await service.tasks[accepted['job_id']]
            job = await call('job.get', {'job_id': accepted['job_id']})
            assert job['state'] == ('CANCELLED' if cancel else 'TIMED_OUT')
            assert not list((service.store.path/'cache').glob('FRINGE-*'))
            assert not (await call('fringe.history'))['results']
        finally:
            await service.close()
    asyncio.run(run())


def test_fringe_agent_plan_and_real_calculation(tmp_path):
    from axiraylab.contracts import Request, new_id
    from axiraylab.service import Service
    async def run():
        service = Service()
        async def call(name, params=None, principal='user'):
            return await service.dispatch(Request(request_id=new_id('REQ'), method=name,
                                                   params=params or {}).model_dump(mode='json'), principal=principal)
        try:
            await call('project.create', {'path': str(tmp_path/'project')})
            image = await call('fringe.example')
            with pytest.raises(ValueError, match='PERMISSION'):
                await call('fringe.import', {'path': 'unused.png'}, principal='agent')
            with pytest.raises(ValueError, match='PERMISSION'):
                await call('fringe.solve', {'image_ref': image['image_ref']}, principal='agent')
            task = await call('agent.start', {'provider': 'REPLAY_TEST', 'permission_mode': 'Execute',
                                              'fringe_request': {'image_ref': image['image_ref']}})
            await service.agent.running[task['run_id']]
            assert service.agent.status(task['run_id'])['state'] == 'PLAN_REVIEW'
            await call('agent.resume', {'run_id': task['run_id'], 'confirmed': True})
            await service.agent.running[task['run_id']]
            result = service.agent.status(task['run_id'])
            assert result['state'] == 'COMPLETED', result.get('message', str(result))
            assert result['tools'] == 1
            assert result['fringe_result']
            assert service.store.project().active_revision == 0
        finally:
            await service.close()
    asyncio.run(run())
