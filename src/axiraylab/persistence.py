"""Service私有存储：不可变资源先落盘，事实变更随后事务提交。"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from axiraylab.contracts import (
    Approval,
    ArtifactRef,
    OpticalModelSnapshot,
    Project,
    Proposal,
    canonical,
    content_hash,
    new_id,
)
from axiraylab.optical_contracts import OpticalSystem, SystemProject, SystemProposal

FORMAT_VERSION = 1


class StoreError(ValueError):
    pass


def local_project_path(path):
    path = Path(path).resolve()
    if os.name == 'nt':
        import ctypes
        anchor = path.anchor
        if ctypes.windll.kernel32.GetDriveTypeW(anchor) != 3:
            raise StoreError('E_FILESYSTEM: 项目工作库需要本地固定磁盘')
        fs = ctypes.create_unicode_buffer(32)
        if not ctypes.windll.kernel32.GetVolumeInformationW(anchor, None, 0, None, None, None, fs, 32):
            raise StoreError('E_FILESYSTEM: 无法确认卷类型')
        if fs.value != 'NTFS':
            raise StoreError('E_FILESYSTEM: 当前开发包只验证NTFS')
    return path


class Store:
    def __init__(self, path, create=False, name='Reference project', snapshot=None):
        self.path = local_project_path(path)
        self.db = None
        self.lock_file = None
        if create:
            self.path.mkdir(parents=True, exist_ok=False)
        if not self.path.is_dir():
            raise StoreError('E_PROJECT: 项目不存在')
        self.lock_file = (self.path / '.write.lock').open('a+b')
        self.lock_file.seek(0)
        if os.fstat(self.lock_file.fileno()).st_size == 0:
            self.lock_file.write(b'0')
            self.lock_file.flush()
        self.lock_file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.lock_file.close()
            self.lock_file = None
            raise StoreError('E_PROJECT_LOCKED: 项目已由另一会话打开') from exc
        try:
            self._open(create, name, snapshot)
        except Exception:
            self.close()
            raise

    def _open(self, create, name, snapshot=None):
        manifest = self.path / 'project.json'
        for child in self.path.rglob('*'):
            if child.is_symlink() or (hasattr(child,'is_junction') and child.is_junction()):
                raise StoreError('E_PATH: 项目不接受符号链接或目录联接')
        if not create:
            info = json.loads(manifest.read_text(encoding='utf-8'))
            if info['format_version'] not in (1, 2):
                raise StoreError('E_MIGRATION_REQUIRED: 未知版本，拒绝写入')
        for folder in ('objects/sha256', 'imports', 'exports', 'cache', 'backups'):
            (self.path / folder).mkdir(parents=True, exist_ok=True)
        database = self.path / 'domain.sqlite'
        if not create and not database.is_file():
            raise StoreError('E_PROJECT: 缺少业务数据库')
        self.db = sqlite3.connect(database, check_same_thread=True)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA busy_timeout=3000')
        if create:
            self.db.execute('PRAGMA journal_mode=WAL')
            self.db.executescript('''
                CREATE TABLE project(id TEXT PRIMARY KEY,name TEXT NOT NULL,revision INTEGER NOT NULL);
                CREATE TABLE artifacts(hash TEXT PRIMARY KEY,ref_json TEXT NOT NULL);
                CREATE TABLE snapshots(revision INTEGER PRIMARY KEY, hash TEXT NOT NULL REFERENCES artifacts(hash));
                CREATE TABLE proposals(id TEXT PRIMARY KEY, json TEXT NOT NULL);
                CREATE TABLE approvals(id TEXT PRIMARY KEY, json TEXT NOT NULL);
                CREATE TABLE jobs(id TEXT PRIMARY KEY, state TEXT NOT NULL,json TEXT NOT NULL);
                CREATE TABLE requests(id TEXT PRIMARY KEY,input_hash TEXT NOT NULL,response TEXT NOT NULL);
                CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,payload TEXT NOT NULL,previous_hash TEXT,event_hash TEXT NOT NULL);
                CREATE TABLE tasks(id TEXT PRIMARY KEY,json TEXT NOT NULL);
                PRAGMA user_version=1;
            ''')
            ref = self.put_json(snapshot or OpticalModelSnapshot())
            with self.db:
                self.db.execute('INSERT INTO project VALUES(?,?,0)', (new_id('P'), name))
                self.db.execute('INSERT INTO snapshots VALUES(0,?)', (ref.hash,))
                self.event('PROJECT_CREATED', {})
            format_version = 2 if isinstance(snapshot, OpticalSystem) else 1
            self.db.execute(f'PRAGMA user_version={format_version}')
            manifest.write_bytes(canonical(dict(format_version=format_version, project_id=self.project().id)))
        if self.db.execute('PRAGMA user_version').fetchone()[0] not in (1, 2):
            raise StoreError('E_MIGRATION_REQUIRED: 需要明确迁移器')
        self.verify()
        info=json.loads(manifest.read_text(encoding='utf-8'))
        if info['format_version'] != self.db.execute('PRAGMA user_version').fetchone()[0]:
            raise StoreError('E_FORMAT_MISMATCH')
        if (info['format_version'] == 2) != isinstance(self.project().snapshot, OpticalSystem):
            raise StoreError('E_FORMAT_MISMATCH: 快照类型与项目格式不同')
        if info['project_id'] != self.project().id:
            raise StoreError('E_PROJECT_ID: 清单与数据库不一致')
        # 服务异常重启后，未完成作业永远不能自动变为成功。
        with self.db:
            for row in self.db.execute("SELECT * FROM jobs WHERE state IN ('RUNNING','QUEUED')").fetchall():
                data = json.loads(row['json'])
                data.update(state='INTERRUPTED', error='Service terminated before completion')
                self.set_job(data)
                self.event('JOB_INTERRUPTED', {'job_id': row['id']})

    def _object_path(self, digest):
        if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise StoreError('E_HASH: 非法资源标识')
        p = self.path / 'objects/sha256' / digest[:2] / digest
        if not p.resolve().is_relative_to(self.path):
            raise StoreError('E_PATH: 资源路径越界')
        return p

    def _put(self, payload, **metadata):
        if len(payload) > 256*1024*1024:
            raise StoreError('E_RESOURCE_SIZE')
        digest = hashlib.sha256(payload).hexdigest()
        target = self._object_path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temp = target.with_name(new_id('tmp'))
            with temp.open('xb') as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, target)
        ref = ArtifactRef(hash=digest, size_bytes=len(payload), **metadata)
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO artifacts VALUES(?,?)', (digest, ref.model_dump_json()))
        return ref

    def put_json(self, data):
        return self._put(canonical(data))

    def put_array(self, array, unit, frame_id, axis_order, producer=None):
        import numpy as np
        a = np.asarray(array)
        a = np.ascontiguousarray(a, dtype='<c16' if np.iscomplexobj(a) else '<f8')
        if not np.isfinite(a).all():
            raise StoreError('E_ARRAY: 缺测必须另附mask，不允许NaN资源')
        meta = dict(kind='array', dtype=a.dtype.str, shape=tuple(a.shape), unit=unit,
                    frame_id=frame_id, axis_order=tuple(axis_order), producer=producer)
        buffer = io.BytesIO()
        np.save(buffer, a, allow_pickle=False)
        return self._put(canonical(meta)+b'\n'+buffer.getvalue(), **meta)

    def read(self, ref):
        p = self._object_path(ref.hash)
        if p.stat().st_size != ref.size_bytes or ref.size_bytes > 256*1024*1024:
            raise StoreError('E_RESOURCE_SIZE')
        data = p.read_bytes()
        if hashlib.sha256(data).hexdigest() != ref.hash:
            raise StoreError('E_HASH: 资源内容已改变')
        return data

    def json(self, ref):
        if ref.kind != 'json':
            raise StoreError('E_RESOURCE_KIND')
        return json.loads(self.read(ref))

    def ref(self, digest):
        row = self.db.execute('SELECT ref_json FROM artifacts WHERE hash=?', (digest,)).fetchone()
        if row is None:
            raise StoreError('E_RESOURCE_MISSING')
        return ArtifactRef.model_validate_json(row[0])

    def project(self):
        p = self.db.execute('SELECT * FROM project').fetchone()
        row = self.db.execute('SELECT hash FROM snapshots WHERE revision=?', (p['revision'],)).fetchone()
        raw = self.read(self.ref(row[0]))
        generic = json.loads(raw).get('schema_version') == '2.0'
        model = (OpticalSystem if generic else OpticalModelSnapshot).model_validate_json(raw)
        return (SystemProject if generic else Project)(id=p['id'], name=p['name'], active_revision=p['revision'], snapshot=model)

    def event(self, kind, payload):
        last = self.db.execute('SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1').fetchone()
        previous = last[0] if last else None
        value = {'kind': kind, 'payload': payload, 'time': time.time()}
        digest = content_hash({'previous': previous, 'value': value})
        self.db.execute('INSERT INTO events(payload,previous_hash,event_hash) VALUES(?,?,?)',
                        (canonical(value).decode(), previous, digest))

    def verify(self):
        if self.db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise StoreError('E_DB_CORRUPT')
        if self.db.execute('PRAGMA foreign_key_check').fetchall():
            raise StoreError('E_DB_REFERENCE')
        for row in self.db.execute('SELECT ref_json FROM artifacts'):
            self.read(ArtifactRef.model_validate_json(row[0]))
        previous = None
        for row in self.db.execute('SELECT * FROM events ORDER BY seq'):
            if row['previous_hash'] != previous or row['event_hash'] != content_hash({'previous': previous, 'value': json.loads(row['payload'])}):
                raise StoreError('E_EVENT_CHAIN')
            previous = row['event_hash']
        self.project()

    def proposal(self, proposal_id):
        row = self.db.execute('SELECT json FROM proposals WHERE id=?', (proposal_id,)).fetchone()
        if row is None:
            raise StoreError('E_PROPOSAL_MISSING')
        generic = json.loads(row[0]).get('schema_version') == '2.0'
        return (SystemProposal if generic else Proposal).model_validate_json(row[0])

    def add_proposal(self, candidate, evidence, dependency_hash, feasible=True, request_id=None, input_hash=None):
        proposal_type = SystemProposal if isinstance(candidate, OpticalSystem) else Proposal
        if isinstance(candidate, OpticalSystem) != isinstance(self.project().snapshot, OpticalSystem):
            raise StoreError('E_PROJECT_TYPE: 禁止原地切换项目格式')
        p = proposal_type(id=new_id('PROP'), base_revision=self.project().active_revision, candidate=candidate,
                     evidence=evidence, dependency_hash=dependency_hash, state='REVIEW_READY' if feasible else 'INVALID')
        with self.db:
            self.db.execute('INSERT INTO proposals VALUES(?,?)', (p.id, p.model_dump_json()))
            self.event('PROPOSAL_CREATED', {'id': p.id, 'hash': content_hash(p)})
            if request_id:
                self.db.execute('INSERT INTO requests VALUES(?,?,?)', (request_id, input_hash, p.model_dump_json()))
        return p

    def approve(self, proposal_id, dependency_hash, actor, request_id=None, input_hash=None):
        p = self.proposal(proposal_id)
        if p.state != 'REVIEW_READY' or p.base_revision != self.project().active_revision or p.dependency_hash != dependency_hash:
            raise StoreError('E_APPROVAL_STALE: 提案不可审核')
        approval = Approval(id=new_id('APPR'), proposal_id=p.id, proposal_hash=content_hash(p),
                            dependency_hash=dependency_hash, actor=actor, expires_at=time.time()+3600)
        with self.db:
            self.db.execute('INSERT INTO approvals VALUES(?,?)', (approval.id, approval.model_dump_json()))
            self.event('USER_APPROVED_REFERENCE', {'approval_id': approval.id, 'actor': actor})
            if request_id:
                self.db.execute('INSERT INTO requests VALUES(?,?,?)', (request_id, input_hash, approval.model_dump_json()))
        return approval

    def cached(self, request_id, input_hash):
        row = self.db.execute('SELECT * FROM requests WHERE id=?', (request_id,)).fetchone()
        if row:
            if row['input_hash'] != input_hash:
                raise StoreError('E_REQUEST_REUSE: 同一请求ID不能改变输入')
            return json.loads(row['response'])

    def commit(self, approval_id, revision, dependency_hash, request_id, input_hash):
        old = self.cached(request_id, input_hash)
        if old is not None:
            return old
        row = self.db.execute('SELECT json FROM approvals WHERE id=?', (approval_id,)).fetchone()
        if row is None:
            raise StoreError('E_APPROVAL_REQUIRED')
        a = Approval.model_validate_json(row[0])
        p = self.proposal(a.proposal_id)
        if (a.state != 'ACTIVE' or a.expires_at <= time.time() or a.proposal_hash != content_hash(p)
                or a.dependency_hash != dependency_hash or p.dependency_hash != dependency_hash
                or p.state != 'REVIEW_READY'):
            raise StoreError('E_APPROVAL_STALE')
        ref = self.put_json(p.candidate)
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.project().active_revision != revision or p.base_revision != revision:
                raise StoreError('E_REVISION_CONFLICT')
            self.db.execute('INSERT INTO snapshots VALUES(?,?)', (revision+1, ref.hash))
            self.db.execute('UPDATE project SET revision=?', (revision+1,))
            for row in self.db.execute('SELECT * FROM proposals').fetchall():
                data = json.loads(row['json'])
                if data['state'] not in ('COMMITTED', 'REJECTED'):
                    data['state'] = 'COMMITTED' if row['id'] == p.id else 'STALE'
                    self.db.execute('UPDATE proposals SET json=? WHERE id=?', (canonical(data).decode(), row['id']))
            for row in self.db.execute('SELECT * FROM approvals').fetchall():
                data = json.loads(row['json'])
                if data['state'] == 'ACTIVE':
                    data['state'] = 'CONSUMED' if row['id'] == a.id else 'STALE'
                    self.db.execute('UPDATE approvals SET json=? WHERE id=?', (canonical(data).decode(), row['id']))
            result = {'revision': revision+1, 'snapshot_id': p.candidate.id}
            self.event('PROJECT_COMMITTED', result)
            self.db.execute('INSERT INTO requests VALUES(?,?,?)', (request_id, input_hash, canonical(result).decode()))
        return result

    def set_job(self, data):
        self.db.execute('INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,json=excluded.json',
                        (data['id'], data['state'], canonical(data).decode()))

    def save_as(self, destination):
        for child in self.path.rglob('*'):
            if child.is_symlink() or (hasattr(child,'is_junction') and child.is_junction()):
                raise StoreError('E_PATH: 另存不跟随符号链接')
        destination = local_project_path(destination)
        if destination == self.path or destination.is_relative_to(self.path):
            raise StoreError('E_PATH: 另存位置不能在源项目内')
        destination.mkdir(parents=True, exist_ok=False)
        with sqlite3.connect(destination / 'domain.sqlite') as copy:
            self.db.backup(copy)
        shutil.copy2(self.path / 'project.json', destination / 'project.json')
        # 源项目持有唯一写锁；复制全部不可变资源与原始导入，保持历史闭包。
        for folder in ('objects', 'imports', 'exports'):
            shutil.copytree(self.path / folder, destination / folder)
        checkpoints = self.path / 'checkpoints.sqlite'
        if checkpoints.exists():
            with sqlite3.connect(checkpoints) as source, sqlite3.connect(destination / 'checkpoints.sqlite') as copy:
                source.backup(copy)
        return str(destination)

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.lock_file is not None:
            self.lock_file.close()
            self.lock_file = None
