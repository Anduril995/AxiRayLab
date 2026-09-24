import asyncio
from pathlib import Path

import pytest

from axiraylab import config
from axiraylab.client import Client
from axiraylab.config import SettingsStore, SettingsUpdate, resolve_user_paths, settings_lock
from axiraylab.runtime import ModelLauncher
from axiraylab.service import Service


def test_installation_data_directory_is_independent_of_appdata(tmp_path):
    application = tmp_path / 'application'
    application.mkdir()
    target = tmp_path / 'persistent-data'
    marker = application / 'userdata.path'
    marker.write_text(str(target), encoding='utf-8')
    first = resolve_user_paths(application, {'LOCALAPPDATA': str(tmp_path / 'host-one')})
    second = resolve_user_paths(application, {'LOCALAPPDATA': str(tmp_path / 'host-two')})
    assert first.root == second.root == target.resolve()
    assert first.source == 'INSTALLATION'
    explicit = resolve_user_paths(application, {'AXIRAYLAB_DATA_DIR': str(tmp_path / 'explicit')})
    assert explicit.source == 'EXPLICIT'
    marker.write_text('relative/path', encoding='utf-8')
    with pytest.raises(ValueError, match='E_DATA_PATH'):
        resolve_user_paths(application, {})
    assert marker.read_text(encoding='utf-8') == 'relative/path'


def update(revision=0, project=None, model=None):
    return SettingsUpdate(expected_revision=revision, project_directory=project, model_manifest=model)


def test_default_does_not_write_program_directory(tmp_path):
    app = tmp_path / '只读程序 中文'
    app.mkdir()
    paths = resolve_user_paths(app, {'LOCALAPPDATA': str(tmp_path / 'local')})
    assert paths.root == tmp_path / 'local' / 'AxiRayLab'
    assert paths.source == 'LOCALAPPDATA'
    assert list(app.iterdir()) == []


def test_portable_and_explicit_directory(tmp_path):
    app = tmp_path / '便携 中文'
    app.mkdir()
    (app / 'portable.flag').touch()
    paths = resolve_user_paths(app, {})
    assert paths.root == app / 'userdata'
    assert paths.source == 'PORTABLE'
    selected = resolve_user_paths(app, {'AXIRAYLAB_DATA_DIR': str(tmp_path / 'selected')})
    assert selected.source == 'EXPLICIT'
    assert selected.root == tmp_path / 'selected'


def test_unwritable_portable_falls_back_visibly(tmp_path, monkeypatch):
    (tmp_path / 'portable.flag').touch()
    original = config.writable_directory

    def denied(path):
        if path == tmp_path / 'userdata':
            raise PermissionError('模拟目录不可写')
        return original(path)

    monkeypatch.setattr(config, 'writable_directory', denied)
    paths = resolve_user_paths(tmp_path, {'LOCALAPPDATA': str(tmp_path / 'local')})
    assert paths.source == 'LOCALAPPDATA'
    assert '未自动迁移' in paths.warning
    assert not (tmp_path / 'userdata').exists()


def test_data_path_errors_do_not_fall_back_silently(tmp_path):
    with pytest.raises(ValueError, match='E_DATA_PATH'):
        resolve_user_paths(tmp_path, {'AXIRAYLAB_DATA_DIR': 'relative'})
    with pytest.raises(ValueError, match='E_DATA_PATH'):
        resolve_user_paths(tmp_path, {})
    blocked = tmp_path / 'file'
    blocked.write_text('keep')
    with pytest.raises(OSError):
        resolve_user_paths(tmp_path, {'AXIRAYLAB_DATA_DIR': str(blocked)})
    assert blocked.read_text() == 'keep'


def test_settings_atomic_failure_conflict_and_restart(tmp_path, monkeypatch):
    paths = resolve_user_paths()
    store = SettingsStore(paths)
    first = store.save(update(project=str(tmp_path)))
    assert SettingsStore(paths).load() == first
    with pytest.raises(ValueError, match='E_SETTINGS_CONFLICT'):
        store.save(update())
    original = store.path.read_bytes()

    def fail_replace(*args):
        raise OSError('模拟提交前磁盘失败')

    with monkeypatch.context() as fault:
        fault.setattr(config.os, 'replace', fail_replace)
        with pytest.raises(OSError):
            store.save(update(1))
    assert store.path.read_bytes() == original
    assert not list(paths.root.glob('.settings-*.tmp'))
    with settings_lock(paths.root):
        with pytest.raises(ValueError, match='E_SETTINGS_BUSY'):
            store.save(update(1))
    assert store.save(update(1)).revision == 2


@pytest.mark.parametrize('raw', [b'{broken', b'{"schema_version":2}', b'x' * 65537],
                         ids=['broken-json', 'future-version', 'oversized'])
def test_bad_settings_preserved(raw):
    store = SettingsStore(resolve_user_paths())
    store.path.write_bytes(raw)
    with pytest.raises(ValueError, match='E_SETTINGS_INVALID'):
        store.load()
    with pytest.raises(ValueError, match='E_SETTINGS_INVALID'):
        store.save(update())
    assert store.path.read_bytes() == raw


def test_settings_invalid_values_and_missing_files(tmp_path):
    store = SettingsStore(resolve_user_paths())
    with pytest.raises(ValueError):
        store.save(update(project='relative'))
    with pytest.raises(ValueError, match='E_SETTINGS_PATH'):
        store.save(update(model=str(tmp_path / 'missing.json')))
    assert not store.path.exists()


def test_runtime_key_uses_selected_directory_and_cleans_up(tmp_path):
    (tmp_path / 'portable.flag').touch()
    paths = resolve_user_paths(tmp_path, {})
    launcher = ModelLauncher(paths=paths)
    try:
        path = launcher.create_keyfile('test-token-only')
        assert path.parent == paths.runtime
        assert path.read_text() == 'test-token-only'
        assert launcher.status['loaded'] is False
    finally:
        launcher.close()
    assert not path.exists()


def test_service_restart_and_competing_writers(tmp_path):
    with Client() as first, Client() as second:
        state = first.call('settings.get')
        assert state['settings']['revision'] == 0
        result = first.call('settings.save', update(project=str(tmp_path)).model_dump())
        with pytest.raises(Exception, match='E_SETTINGS_CONFLICT'):
            second.call('settings.save', update().model_dump())
        assert second.call('settings.get') == result
    with Client() as reopened:
        assert reopened.call('settings.get') == result
        assert reopened.call('runtime.status')['model']['loaded'] is False
        assert Path(result['paths']['settings_file']).is_file()


def test_agent_cannot_change_user_settings():
    async def run():
        service = Service()
        try:
            from axiraylab.contracts import Request
            request = Request(request_id='REQ-settings', method='settings.save', params=update().model_dump())
            with pytest.raises(ValueError, match='E_PERMISSION'):
                await service.dispatch(request.model_dump(mode='json'), principal='agent', mode='Execute', plan_confirmed=True)
            assert service.settings_store is None
        finally:
            service.owned.close()
    asyncio.run(run())
