import numpy as np
import pytest

from axiraylab.algorithm_contracts import AlgorithmPipeline
from axiraylab.algorithm_library import catalogue
from axiraylab.backend_contracts import FringeSettings
from axiraylab.client import Client
from axiraylab.compute.fringe import reconstruct


@pytest.mark.parametrize('preprocess', ['identity', 'gaussian'])
@pytest.mark.parametrize('phase', ['unwrap-xy', 'unwrap-yx'])
def test_pipeline_against_independent_wavefront(preprocess, phase):
    # 真值由解析波前独立生成，容差沿用原单图验收域。
    y, x = np.mgrid[:256, :256]
    u, v = (x-127.5)/83.2, (y-127.5)/83.2
    truth = 70e-9*(2*(u*u+v*v)-1)+35e-9*(u*u-v*v)
    image = .5+.35*np.cos(2*np.pi*(.125*x+.0625*y+truth/632.8e-9))
    image += np.random.default_rng(42).normal(0, .003, image.shape)
    settings = FringeSettings(pipeline=AlgorithmPipeline(preprocess=preprocess, phase=phase))
    summary, arrays = reconstruct(image, settings)
    mask = arrays['mask'] > 0
    centered = truth[mask]-truth[mask].mean()
    assert np.sqrt(np.mean((arrays['corrected_m'][mask]-centered)**2)) < 12e-9
    assert abs(summary['metrics']['pv_m']-np.ptp(centered)) < 30e-9
    np.testing.assert_array_equal(arrays['intensity'], image)
    assert [row['id'] for row in summary['algorithms']] == [preprocess, 'fft-carrier', phase, 'zernike-six']
    if preprocess == 'gaussian':
        _, raw = reconstruct(image, FringeSettings())
        assert np.max(np.abs(arrays['corrected_m']-raw['corrected_m'])) > 1e-12


def test_catalogue_and_reject_unregistered_algorithm():
    assert len(catalogue()) == 14
    with pytest.raises(ValueError):
        AlgorithmPipeline(preprocess='external.py')
    with pytest.raises(ValueError):
        AlgorithmPipeline(gaussian_sigma_px=10.)


def test_legacy_settings_keep_original_defaults():
    settings = FringeSettings.model_validate_json('{"wavelength_m": 6.328e-7}')
    assert settings.pipeline == AlgorithmPipeline()


def test_algorithm_configuration_is_not_agent_writable(tmp_path):
    import asyncio

    from axiraylab.contracts import Request
    from axiraylab.service import Service

    async def run():
        service = Service()
        try:
            listing = Request(request_id='list', method='algorithm.list')
            assert len((await service.dispatch(listing.model_dump(mode='json'), principal='agent'))['algorithms']) == 14
            update = Request(request_id='save', method='algorithm.save', params={
                'expected_revision': 0, 'pipeline': AlgorithmPipeline().model_dump(mode='json')})
            with pytest.raises(ValueError, match='E_PERMISSION'):
                await service.dispatch(update.model_dump(mode='json'), principal='agent', plan_confirmed=True)
        finally:
            await service.close()
    asyncio.run(run())


def test_selection_compute_and_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv('AXIRAYLAB_DATA_DIR', str(tmp_path/'user'))
    project = str(tmp_path/'project')
    pipeline = AlgorithmPipeline(preprocess='gaussian', phase='unwrap-yx', gaussian_sigma_px=.6).model_dump(mode='json')
    with Client() as client:
        assert len(client.call('algorithm.list')['algorithms']) == 14
        client.call('project.create', {'path': project})
        saved = client.call('algorithm.save', {'expected_revision': 0, 'pipeline': pipeline})
        with pytest.raises(RuntimeError, match='E_ALGORITHM_REVISION'):
            client.call('algorithm.save', {'expected_revision': 0, 'pipeline': pipeline})
        image = client.call('fringe.example')
        job = client.call('fringe.solve', {'image_ref': image['image_ref'], 'settings': {'pipeline': pipeline}}, 0)
        result = client.wait_job(job['job_id'])
        assert result['state'] == 'SUCCEEDED', result
        ref = result['result']
        view = client.call('fringe.view', {'result_ref': ref})
        assert view['calculation']['settings']['pipeline'] == pipeline
        assert view['calculation']['algorithms'][0]['parameters'] == {'gaussian_sigma_px': .6}
        client.call('project.save')
    with Client() as client:
        client.call('project.open', {'path': project})
        assert client.call('algorithm.get') == saved
        assert client.call('fringe.view', {'result_ref': ref}) == view


def test_gui_library_select_save_compute_restore(qtbot, tmp_path, monkeypatch):
    from axiraylab.gui import Window
    monkeypatch.setenv('AXIRAYLAB_DATA_DIR', str(tmp_path/'user'))
    window = Window()
    qtbot.addWidget(window)
    try:
        window.show()
        context = window.client.call('project.create', {'path': str(tmp_path/'project')})
        window.update_context(context)
        panel = window.algorithm_panel
        qtbot.waitUntil(lambda: panel.loaded and bool(panel.buttons), timeout=15000)
        window.tabs.setCurrentIndex(window.algorithm_tab_index)
        assert len(panel.rows) == 14
        assert not panel.buttons['skimage-quality-unwrap'].isEnabled()
        panel.buttons['gaussian'].click()
        panel.buttons['unwrap-yx'].click()
        panel.sigma.setValue(.6)
        panel.save()
        qtbot.waitUntil(lambda: panel.revision == 1, timeout=15000)
        fringe = window.fringe_panel
        panel.open_fringe()
        fringe.example()
        qtbot.waitUntil(lambda: fringe.image_ref is not None, timeout=15000)
        fringe.solve()
        qtbot.waitUntil(lambda: fringe.result_ref is not None, timeout=30000)
        assert 'gaussian v1.0' in fringe.summary.toPlainText()
        qtbot.waitUntil(lambda: fringe.history.count() == 1, timeout=10000)
        panel.restore(AlgorithmPipeline().model_dump(mode='json'))
        fringe.open_history(fringe.history.item(0))
        qtbot.waitUntil(lambda: panel.pipeline['preprocess'] == 'gaussian', timeout=10000)
        assert panel.pipeline['phase'] == 'unwrap-yx'
        assert panel.sigma.value() == .6
    finally:
        window.close()


def test_archived_sources_integrity_and_not_executable():
    import hashlib
    import json
    from pathlib import Path
    import axiraylab
    root = Path(axiraylab.__file__).parent/'assets/algorithm_sources/scikit-image-0.25.2'
    manifest = json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    archived = {s.id: s for s in catalogue() if s.status == 'archived'}
    assert len(archived) == 8
    assert len([s for s in catalogue() if s.status == 'available']) == 6
    assert {a['id'] for a in manifest['algorithms']} == set(archived)
    for file in manifest['files']:
        assert hashlib.sha256((root/file['path']).read_bytes()).hexdigest() == file['sha256']
    for item in manifest['algorithms']:
        spec = archived[item['id']]
        assert spec.license == item['license']
        assert manifest['commit'] in spec.source_url
        assert 'def '+item['function']+'(' in (root/item['file']).read_text(encoding='utf-8')
        for field in ('preprocess', 'phase'):
            with pytest.raises(ValueError):
                AlgorithmPipeline(**{field: spec.id})
