"""用户配置与便携目录；独立于光学项目，配置损坏时保留原文件。"""
from __future__ import annotations

import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from axiraylab.contracts import Contract


class UserSettings(Contract):
    schema_version: Literal[1] = 1
    revision: int = Field(default=0, ge=0)
    project_directory: str | None = None
    model_manifest: str | None = None

    @field_validator('project_directory', 'model_manifest')
    @classmethod
    def absolute_path(cls, value):
        if value is not None and (not value or not Path(value).is_absolute()):
            raise ValueError('必须使用绝对路径')
        return value


class SettingsUpdate(Contract):
    expected_revision: int = Field(ge=0)
    project_directory: str | None
    model_manifest: str | None


def application_directory():
    # onedir的三个入口共用exe所在目录；源码运行不依赖当前工作目录。
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]


def writable_directory(path):
    path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=path) as probe:
        probe.write(b'1')
        probe.flush()


@dataclass(frozen=True)
class UserPaths:
    root: Path
    source: str
    warning: str | None = None

    @property
    def runtime(self):
        return self.root / 'runtime'

    def describe(self):
        return {'root': str(self.root), 'source': self.source, 'warning': self.warning,
                'settings_file': str(self.root / 'settings.json'), 'runtime_directory': str(self.runtime)}


def resolve_user_paths(app_dir=None, environ=None):
    env = os.environ if environ is None else environ
    app_dir = application_directory() if app_dir is None else Path(app_dir).resolve()
    override = env.get('AXIRAYLAB_DATA_DIR')
    if override:
        path = Path(override)
        if not path.is_absolute():
            raise ValueError('E_DATA_PATH: AXIRAYLAB_DATA_DIR必须是绝对路径')
        writable_directory(path)
        return UserPaths(path.resolve(), 'EXPLICIT')
    warning = None
    if (app_dir / 'portable.flag').is_file():
        try:
            path = app_dir / 'userdata'
            writable_directory(path)
            return UserPaths(path.resolve(), 'PORTABLE')
        except OSError:
            warning = '便携数据目录不可写，已使用本地用户目录；原便携数据保留，未自动迁移。'
    location_file = app_dir / 'userdata.path'
    if location_file.is_file():
        # 安装级路径避免打包宿主的AppData重定向影响桌面启动，路径文件不含凭据。
        try:
            with location_file.open('r', encoding='utf-8') as stream:
                location = stream.read(4097).strip()
            path = Path(location)
            if not location or len(location) > 4096 or not path.is_absolute():
                raise ValueError()
            writable_directory(path)
            return UserPaths(path.resolve(), 'INSTALLATION', warning)
        except (OSError, ValueError):
            raise ValueError('E_DATA_PATH: userdata.path无效或目标不可写，请检查安装数据目录') from None
    local = env.get('LOCALAPPDATA')
    if not local or not Path(local).is_absolute():
        raise ValueError('E_DATA_PATH: 缺少有效LOCALAPPDATA，请显式指定AXIRAYLAB_DATA_DIR')
    path = Path(local) / 'AxiRayLab'
    writable_directory(path)
    return UserPaths(path.resolve(), 'LOCALAPPDATA', warning)


@contextmanager
def settings_lock(root):
    # 锁文件持续保留；OS文件锁在进程退出时释放，避免崩溃遗留逻辑锁。
    with (root / 'settings.lock').open('a+b') as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            def lock():
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock():
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def lock():
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def unlock():
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        try:
            lock()
        except OSError as exc:
            raise ValueError('E_SETTINGS_BUSY: 另一进程正在保存设置') from exc
        try:
            yield
        finally:
            unlock()


class SettingsStore:
    def __init__(self, paths):
        self.paths = paths
        self.path = paths.root / 'settings.json'

    def load(self):
        if not self.path.exists():
            return UserSettings()
        try:
            with self.path.open('rb') as stream:
                raw = stream.read(65537)
            if len(raw) > 65536:
                raise ValueError('设置文件超过64KiB')
            return UserSettings.model_validate_json(raw)
        except (OSError, ValueError) as exc:
            raise ValueError('E_SETTINGS_INVALID: 设置损坏、版本不支持或不可读；原文件保留') from exc

    def save(self, update):
        with settings_lock(self.paths.root):
            current = self.load()
            if current.revision != update.expected_revision:
                raise ValueError('E_SETTINGS_CONFLICT: 请重新读取设置后保存')
            result = UserSettings(revision=current.revision + 1,
                                  project_directory=update.project_directory, model_manifest=update.model_manifest)
            serialized = result.model_dump_json(indent=2)
            if len(serialized.encode('utf-8')) > 65536:
                raise ValueError('E_SETTINGS_SIZE: 设置文件超过64KiB')
            if result.project_directory is not None and not Path(result.project_directory).is_dir():
                raise ValueError('E_SETTINGS_PATH: 项目默认目录不存在')
            if result.model_manifest is not None and not Path(result.model_manifest).is_file():
                raise ValueError('E_SETTINGS_PATH: 模型清单不存在')
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.paths.root,
                                                 prefix='.settings-', suffix='.tmp', delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(serialized)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
            return result
