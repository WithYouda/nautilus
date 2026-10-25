"""Synthetic encrypted staging, process death and authorization boundaries."""
from copy import deepcopy
import errno
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys

from cryptography.fernet import Fernet
import pytest

from app.sync_blobs import BlobStore
from app.sync_storage import PayloadCipher, SyncStorageError


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def declaration(raw=b"synthetic-original-content", *, chunk_bytes=8, sha=None):
    descriptor = dict(sha256=sha or digest(raw), byte_length=len(raw), codec="raw")
    manifest = dict(sha256=descriptor["sha256"], byte_length=len(raw), chunk_bytes=chunk_bytes,
                    chunk_hashes=[digest(raw[index:index + chunk_bytes]) for index in range(0, len(raw), chunk_bytes)])
    return descriptor, manifest


class Grants:
    def __init__(self):
        self.allowed = {}
        self.calls = []

    def allow(self, peer, group, descriptor):
        self.allowed[(peer, group, descriptor["sha256"])] = dict(descriptor)

    def __call__(self, peer, group, descriptor):
        self.calls.append((peer, group, descriptor))
        if self.allowed.get((peer, group, descriptor["sha256"])) != descriptor:
            raise ValueError("not an authorized group member")


@pytest.fixture
def staging(tmp_path):
    key, grants = Fernet.generate_key(), Grants()
    root = tmp_path / "staging"
    def open_store(**options):
        return BlobStore(root, PayloadCipher(key), budget_bytes=options.get("budget_bytes", 4 * 1024 * 1024),
                         chunk_bytes=options.get("chunk_bytes", 8), authorize=grants)
    return root, key, grants, open_store


def register(store, grants, raw=b"synthetic-original-content", *, peer="peer", group="group", **options):
    descriptor, manifest = declaration(raw, **options)
    grants.allow(peer, group, descriptor)
    store.register(peer, group, descriptor, manifest)
    return descriptor, manifest


def send(store, descriptor, manifest, raw, *, peer="peer", group="group"):
    for index in range(len(manifest["chunk_hashes"])):
        offset = index * manifest["chunk_bytes"]
        store.put(peer, group, descriptor["sha256"], index, raw[offset:offset + manifest["chunk_bytes"]])


def test_interruption_reopen_only_missing_ranges_and_durable_completion(staging):
    root, key, grants, open_store = staging
    raw = b"synthetic-original-content"
    store = open_store()
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    store.put("peer", "group", sha, 0, raw[:8])
    store.put("peer", "group", sha, 2, raw[16:24])
    resumed = open_store()
    assert resumed.missing("peer", "group", sha) == [dict(first_index=1, last_index=1), dict(first_index=3, last_index=3)]
    assert resumed.verify("peer", "group", sha) is False
    with pytest.raises(SyncStorageError, match="sync_blob_incomplete"):
        resumed.iter_bytes("peer", "group", sha)
    send(resumed, descriptor, manifest, raw)
    assert resumed.missing("peer", "group", sha) == []
    with pytest.raises(SyncStorageError, match="sync_blob_incomplete"):
        resumed.iter_bytes("peer", "group", sha)
    assert resumed.verify("peer", "group", sha)
    assert b"".join(open_store().iter_bytes("peer", "group", sha)) == raw
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in root.iterdir())
    assert all(raw[:8] not in path.read_bytes() and b"chunk_hashes" not in path.read_bytes() for path in root.iterdir())


@pytest.mark.parametrize("mutation", [
    lambda d, m: m.update(path="../../outside"),
    lambda d, m: m.update(sha256="f" * 64),
    lambda d, m: m.update(byte_length=True),
    lambda d, m: m.update(chunk_bytes=9),
    lambda d, m: m.update(chunk_bytes=0),
    lambda d, m: m.update(chunk_hashes=m["chunk_hashes"][:-1]),
    lambda d, m: m.update(chunk_hashes=["x" * 64] * len(m["chunk_hashes"])),
    lambda d, m: d.update(sha256="../etc/passwd"),
    lambda d, m: d.update(byte_length=2**53),
    lambda d, m: d.update(codec=[]),
])
def test_malformed_manifest_and_descriptor_rejected(staging, mutation):
    root, key, grants, open_store = staging
    store = open_store()
    descriptor, manifest = declaration()
    mutation(descriptor, manifest)
    with pytest.raises(SyncStorageError, match="sync_blob_(manifest|descriptor)"):
        store.register("peer", "group", descriptor, manifest)
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("index,raw", [(-1, b"syntheti"), (True, b"syntheti"), (100, b"syntheti"), (0, b"wrong!!!"), (0, b"synthet"), (0, b"synthetiX"), (0, bytearray(b"syntheti"))])
def test_bad_chunk_index_length_or_hash_never_persisted(staging, index, raw):
    root, key, grants, open_store = staging
    store = open_store()
    descriptor, manifest = register(store, grants)
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    with pytest.raises(SyncStorageError, match="sync_blob_(index|chunk_mismatch)"):
        store.put("peer", "group", descriptor["sha256"], index, raw)
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}


def test_manifest_collision_does_not_replace_registered_declaration(staging):
    root, key, grants, open_store = staging
    store = open_store()
    descriptor, manifest = register(store, grants)
    changed = deepcopy(manifest)
    changed["chunk_hashes"][0] = "a" * 64
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    with pytest.raises(SyncStorageError, match="sync_blob_manifest_collision"):
        store.register("peer", "group", descriptor, changed)
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}


def test_group_isolation_reauthorization_and_no_unauthorized_hash_probe(staging):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    send(store, descriptor, manifest, raw)
    assert store.verify("peer", "group", sha)
    register(store, grants, raw, peer="other", group="other-group")
    assert store.missing("other", "other-group", sha) == [dict(first_index=0, last_index=3)]
    for group, probe in (("group", sha), ("other-group", sha), ("group", "f" * 64)):
        for action in (
            lambda: store.missing("intruder", group, probe),
            lambda: store.put("intruder", group, probe, 0, raw[:8]),
            lambda: store.verify("intruder", group, probe),
            lambda: store.iter_bytes("intruder", group, probe),
            lambda: store.discard("intruder", group, probe),
        ):
            count = len(grants.calls)
            with pytest.raises(SyncStorageError, match="^sync_blob_unavailable$"):
                action()
            assert len(grants.calls) == count + 1
    iterator = store.iter_bytes("peer", "group", sha)
    assert next(iterator) == raw[:8]
    grants.allowed.pop(("peer", "group", sha))
    with pytest.raises(SyncStorageError, match="sync_blob_unavailable"):
        next(iterator)
    assert open_store().missing("other", "other-group", sha) == [dict(first_index=0, last_index=3)]


def test_budget_and_disk_shortage_preserve_existing_blocks(staging, monkeypatch):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    store.put("peer", "group", sha, 0, raw[:8])
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    limited = open_store(budget_bytes=4096)
    # A smaller host budget must refuse growth, not evict existing blocks.
    with pytest.raises(SyncStorageError, match="sync_blob_budget"):
        limited.put("peer", "group", sha, 1, raw[8:16])
    d, m = declaration(b"another-original")
    grants.allow("peer", "new-group", d)
    with pytest.raises(SyncStorageError, match="sync_blob_budget"):
        limited.register("peer", "new-group", d, m)
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}
    import app.sync_blobs as module
    monkeypatch.setattr(module.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 0})())
    with pytest.raises(SyncStorageError, match="sync_blob_space"):
        store.put("peer", "group", sha, 1, raw[8:16])
    with pytest.raises(SyncStorageError, match="sync_blob_space"):
        store.register("peer", "new-group", d, m)
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}


def test_actual_write_space_error_has_fixed_code_and_preserves_acked_block(staging, monkeypatch):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    store.put("peer", "group", sha, 0, raw[:8])
    before = {path.name: path.read_bytes() for path in root.iterdir()}
    original = os.fsync
    def no_space(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.ENOSPC, "synthetic private path must not escape")
        original(fd)
    monkeypatch.setattr(os, "fsync", no_space)
    with pytest.raises(SyncStorageError, match="^sync_blob_space$"):
        store.put("peer", "group", sha, 1, raw[8:16])
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}
    assert store.missing("peer", "group", sha) == [dict(first_index=1, last_index=3)]


def test_separate_workspace_instances_do_not_share_blob_state(staging, tmp_path):
    root, key, grants, open_store = staging
    raw = b"synthetic-original-content"
    first = open_store()
    descriptor, manifest = register(first, grants, raw)
    send(first, descriptor, manifest, raw)
    assert first.verify("peer", "group", descriptor["sha256"])
    second = BlobStore(tmp_path / "another-workspace", PayloadCipher(key), budget_bytes=4194304,
                       chunk_bytes=8, authorize=grants)
    second.register("peer", "group", descriptor, manifest)
    assert second.missing("peer", "group", descriptor["sha256"]) == [dict(first_index=0, last_index=3)]


def test_corrupt_block_only_requests_that_block_and_repair_requires_verification(staging):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    send(store, descriptor, manifest, raw)
    assert store.verify("peer", "group", sha)
    corrupt = next(root.glob("*.chunk.1"))
    corrupt.write_bytes(b"damaged encrypted chunk")
    resumed = open_store()
    with pytest.raises(SyncStorageError, match="sync_blob_incomplete"):
        resumed.iter_bytes("peer", "group", sha)
    assert resumed.missing("peer", "group", sha) == [dict(first_index=1, last_index=1)]
    resumed.put("peer", "group", sha, 1, raw[8:16])
    assert resumed.verify("peer", "group", sha)
    assert b"".join(resumed.iter_bytes("peer", "group", sha)) == raw


def test_whole_hash_mismatch_never_complete_and_empty_blob_is_valid(staging):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw, sha="f" * 64)
    send(store, descriptor, manifest, raw)
    assert not store.verify("peer", "group", descriptor["sha256"])
    assert store.missing("peer", "group", descriptor["sha256"]) == []
    assert list(root.glob("*.complete")) == []
    with pytest.raises(SyncStorageError, match="sync_blob_incomplete"):
        store.iter_bytes("peer", "group", descriptor["sha256"])
    empty, _ = register(store, grants, b"", group="empty")
    assert store.verify("peer", "empty", empty["sha256"])
    assert list(open_store().iter_bytes("peer", "empty", empty["sha256"])) == []
    store.discard("peer", "group", descriptor["sha256"])
    assert open_store().verify("peer", "empty", empty["sha256"])


def test_process_exit_before_second_chunk_fsync_only_recovers_first(staging):
    root, key, grants, open_store = staging
    raw = b"synthetic-original-content"
    descriptor, manifest = declaration(raw)
    grants.allow("peer", "group", descriptor)
    code = '''
import os, stat, sys
from pathlib import Path
from app.sync_blobs import BlobStore
from app.sync_storage import PayloadCipher
from test_sync_blobs import declaration
raw = b"synthetic-original-content"
d, m = declaration(raw)
store = BlobStore(Path(sys.argv[1]), PayloadCipher(sys.argv[2].encode()), budget_bytes=4194304,
                  chunk_bytes=8, authorize=lambda *args: None)
store.register("peer", "group", d, m)
store.put("peer", "group", d["sha256"], 0, raw[:8])
original = os.fsync
def stop_before_fsync(fd):
    if stat.S_ISREG(os.fstat(fd).st_mode):
        os._exit(73)
    original(fd)
os.fsync = stop_before_fsync
store.put("peer", "group", d["sha256"], 1, raw[8:16])
'''
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]))
    result = subprocess.run([sys.executable, "-c", code, str(root), key.decode()], env=environment, capture_output=True)
    assert result.returncode == 73, result.stderr.decode()
    resumed = open_store()
    assert resumed.missing("peer", "group", descriptor["sha256"]) == [dict(first_index=1, last_index=3)]
    resumed.put("peer", "group", descriptor["sha256"], 1, raw[8:16])
    assert resumed.missing("peer", "group", descriptor["sha256"]) == [dict(first_index=2, last_index=3)]


def test_reject_symlink_root_insecure_directory_and_symlink_chunk(staging, tmp_path):
    root, key, grants, open_store = staging
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    root.symlink_to(outside)
    with pytest.raises(SyncStorageError, match="sync_blob_unsafe_path"):
        open_store()
    root.unlink()
    root.mkdir(mode=0o755)
    with pytest.raises(SyncStorageError, match="sync_blob_unsafe_path"):
        open_store()
    root.chmod(0o700)
    store = open_store()
    descriptor, manifest = register(store, grants)
    chunk = next(root.glob("*.manifest")).with_suffix(".chunk.0")
    target = outside / "untouched"
    target.write_bytes(b"untouched")
    chunk.symlink_to(target)
    with pytest.raises(SyncStorageError, match="sync_blob_unsafe_path"):
        store.put("peer", "group", descriptor["sha256"], 0, b"syntheti")
    assert target.read_bytes() == b"untouched"


def test_read_chunk_random_access_only_reads_requested_index_and_reauthorizes(staging, monkeypatch):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    send(store, descriptor, manifest, raw)
    with pytest.raises(SyncStorageError, match="sync_blob_unavailable"):
        store.read_chunk("peer", "group", sha, 0)
    assert store.verify("peer", "group", sha)
    resumed = open_store()
    indices = []
    original = resumed._chunk
    def selected(fd, entry, index):
        indices.append(index)
        return original(fd, entry, index)
    monkeypatch.setattr(resumed, "_chunk", selected)
    monkeypatch.setattr(resumed, "_verify", lambda *_: pytest.fail("random access scanned the whole blob"))
    for index in (3, 0, 2, 1):
        assert resumed.read_chunk("peer", "group", sha, index) == raw[index * 8:(index + 1) * 8]
    assert indices == [3, 0, 2, 1]
    for index in (-1, True, 4):
        with pytest.raises(SyncStorageError, match="sync_blob_index"):
            resumed.read_chunk("peer", "group", sha, index)
    grants.allowed.pop(("peer", "group", sha))
    with pytest.raises(SyncStorageError, match="sync_blob_unavailable"):
        resumed.read_chunk("peer", "group", sha, 0)


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_read_chunk_damaged_block_revokes_completion_preserves_other_blocks(staging, damage):
    root, key, grants, open_store = staging
    store = open_store()
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    send(store, descriptor, manifest, raw)
    assert store.verify("peer", "group", sha)
    original = {path.name: path.read_bytes() for path in root.glob("*.chunk.*")}
    selected = next(root.glob("*.chunk.2"))
    if damage == "missing":
        selected.unlink()
    else:
        selected.write_bytes(b"damaged ciphertext")
    with pytest.raises(SyncStorageError, match="sync_blob_integrity"):
        store.read_chunk("peer", "group", sha, 2)
    assert list(root.glob("*.complete")) == []
    assert store.missing("peer", "group", sha) == [dict(first_index=2, last_index=2)]
    assert all(path.read_bytes() == original[path.name] for path in root.glob("*.chunk.*") if path != selected)
    with pytest.raises(SyncStorageError, match="sync_blob_unavailable"):
        store.read_chunk("peer", "group", sha, 0)


def test_process_exit_during_discard_recovers_intent_without_losing_other_group(tmp_path):
    key=Fernet.generate_key();root=tmp_path/'blocks'
    code='''
import os,sys
from pathlib import Path
from test_sync_blobs import declaration
from app.sync_blobs import BlobStore
from app.sync_storage import PayloadCipher
store=BlobStore(Path(sys.argv[1]),PayloadCipher(sys.argv[2].encode()),budget_bytes=1024*1024,authorize=lambda *a:None)
for group in ('discarded','keep'):
    raw=b'synthetic-content';p,m=declaration(raw)
    store.register('peer',group,p,m)
    for i in range(len(m['chunk_hashes'])):store.put('peer',group,p['sha256'],i,raw[i*8:(i+1)*8])
    assert store.verify('peer',group,p['sha256'])
original=os.unlink
def stop(name,*args,**kwargs):
    original(name,*args,**kwargs)
    if str(name).endswith('.manifest'):os._exit(73)
os.unlink=stop
store.discard('peer','discarded',p['sha256'])
'''
    result=subprocess.run([sys.executable,'-c',code,str(root),key.decode()],env={**os.environ,'PYTHONPATH':os.pathsep.join(['backend','backend/tests'])},capture_output=True,text=True,timeout=10)
    assert result.returncode==73,result.stderr
    p,m=declaration(b'synthetic-content')
    store=BlobStore(root,PayloadCipher(key),budget_bytes=1024*1024,authorize=lambda *args:None)
    assert not store.local_files('discarded',p['sha256'])
    assert b''.join(store.iter_bytes('peer','keep',p['sha256']))==b'synthetic-content'
