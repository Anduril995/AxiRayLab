import pytest

from axiraylab.contracts import OpticalModelSnapshot
from axiraylab.persistence import Store, StoreError


def prepare(store):
    ref = store.put_json({'reference': True})
    return store.add_proposal(OpticalModelSnapshot(beta_rad=0.), ref, 'a'*64)


def test_approval_commit_reopen_and_idempotency(tmp_path):
    path = tmp_path/'中文 空格.olm'
    s = Store(path, create=True)
    p = prepare(s)
    a = s.approve(p.id, 'a'*64, 'test-operator')
    out = s.commit(a.id, 0, 'a'*64, 'REQ1', 'b'*64)
    assert s.commit(a.id, 0, 'a'*64, 'REQ1', 'b'*64) == out
    with pytest.raises(StoreError):
        s.commit(a.id, 1, 'a'*64, 'REQ2', 'c'*64)
    s.save_as(tmp_path/'另存.olm')
    s.close()
    for folder in (path, tmp_path/'另存.olm'):
        s = Store(folder)
        assert s.project().active_revision == 1
        assert s.project().snapshot.beta_rad == 0.
        s.close()


def test_stale_dependency_and_unapproved(tmp_path):
    s = Store(tmp_path/'project', create=True)
    try:
        p = prepare(s)
        a = s.approve(p.id, 'a'*64, 'operator')
        with pytest.raises(StoreError):
            s.commit(a.id, 0, 'd'*64, 'R', 'a'*64)
        with pytest.raises(StoreError):
            s.commit('missing', 0, 'a'*64, 'R', 'a'*64)
        assert s.project().active_revision == 0
    finally:
        s.close()


def test_hash_tampering_and_exclusive_lock(tmp_path):
    path = tmp_path/'project'
    s = Store(path, create=True)
    with pytest.raises(StoreError):
        Store(path)
    ref = s.put_json({'x':1})
    s._object_path(ref.hash).write_bytes(b'tampered')
    s.close()
    with pytest.raises(StoreError):
        Store(path)


def test_array_metadata_is_hashed(tmp_path):
    s = Store(tmp_path/'project', create=True)
    try:
        one = s.put_array([[1.,2.]], 'm', 'WORLD', ('row','xyz'))
        two = s.put_array([[1.,2.]], 'rad', 'WORLD', ('row','xyz'))
        assert one.hash != two.hash
        assert s.read(one)
    finally:
        s.close()


def test_interrupted_recovery(tmp_path):
    path = tmp_path/'project'
    s = Store(path, create=True)
    with s.db:
        s.set_job({'id':'J','state':'RUNNING'})
    s.close()
    s = Store(path)
    assert s.db.execute('SELECT state FROM jobs').fetchone()[0] == 'INTERRUPTED'
    s.close()
