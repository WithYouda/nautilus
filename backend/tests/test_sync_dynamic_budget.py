"""Changing disk quotas pause staging growth without losing received data."""
from cryptography.fernet import Fernet
import pytest

from app.sync_blobs import BlobStore
from app.sync_storage import PayloadCipher, SyncStorageError
from app.sync_transport import TransportHost
from test_sync_blobs import Grants, declaration, register, send
from test_sync_receive import peer


def test_live_blob_quota_shrink_and_resume_preserve_acknowledged_chunks(tmp_path):
    quota = {"bytes": 1024 * 1024}
    grants = Grants()
    store = BlobStore(tmp_path / "staging", PayloadCipher(Fernet.generate_key()),
                      budget_bytes=lambda: quota["bytes"], chunk_bytes=8, authorize=grants)
    raw = b"synthetic-original-content"
    descriptor, manifest = register(store, grants, raw)
    sha = descriptor["sha256"]
    store.put("peer", "group", sha, 0, raw[:8])
    before = {path.name: path.read_bytes() for path in store.root.iterdir()}

    quota["bytes"] = 0
    # Replays and reads need no new reservation; new writes must pause.
    store.register("peer", "group", descriptor, manifest)
    store.put("peer", "group", sha, 0, raw[:8])
    with pytest.raises(SyncStorageError, match="^sync_blob_budget$"):
        store.put("peer", "group", sha, 1, raw[8:16])
    another, chunks = declaration(b"another-original")
    grants.allow("peer", "another-group", another)
    with pytest.raises(SyncStorageError, match="^sync_blob_budget$"):
        store.register("peer", "another-group", another, chunks)
    assert store.missing("peer", "group", sha) == [dict(first_index=1, last_index=3)]
    assert before == {path.name: path.read_bytes() for path in store.root.iterdir()}

    quota["bytes"] = 1024 * 1024
    send(store, descriptor, manifest, raw)
    quota["bytes"] = 0
    with pytest.raises(SyncStorageError, match="^sync_blob_budget$"):
        store.verify("peer", "group", sha)
    assert store.missing("peer", "group", sha) == []
    quota["bytes"] = 1024 * 1024
    assert store.verify("peer", "group", sha)
    assert b"".join(store.iter_bytes("peer", "group", sha)) == raw


@pytest.mark.parametrize("dynamic", [False, True])
def test_reopening_below_manifest_size_does_not_report_corruption(tmp_path, dynamic):
    root = tmp_path / "staging"
    cipher, grants = PayloadCipher(Fernet.generate_key()), Grants()
    store = BlobStore(root, cipher, budget_bytes=1024 * 1024, chunk_bytes=8, authorize=grants)
    raw = b"synthetic-original-content"
    descriptor, _ = register(store, grants, raw)
    sha = descriptor["sha256"]
    store.put("peer", "group", sha, 0, raw[:8])
    before = {path.name: path.read_bytes() for path in root.iterdir()}

    reopened = BlobStore(root, cipher, budget_bytes=(lambda: 0) if dynamic else 0,
                         chunk_bytes=8, authorize=grants)
    assert reopened.missing("peer", "group", sha) == [dict(first_index=1, last_index=3)]
    with pytest.raises(SyncStorageError, match="^sync_blob_budget$"):
        reopened.put("peer", "group", sha, 1, raw[8:16])
    assert before == {path.name: path.read_bytes() for path in root.iterdir()}


def test_dynamic_total_budget_keeps_both_buckets_bounded_and_rechecks_sql_staging(tmp_path):
    quota = {"total": 128 * 1024 + 1}
    with peer(tmp_path, "A") as (_, runtime, __, ___):
        host = TransportHost(runtime, budget_bytes=lambda: quota["total"], synthetic_only=True)
        assert host.stage_budget == host.blobs.budget_bytes == quota["total"] // 2
        assert host.stage_budget + host.blobs.budget_bytes <= quota["total"]
        host.stage_space(0)
        quota["total"] = 8191
        assert host.stage_budget == host.blobs.budget_bytes == 4095
        with pytest.raises(SyncStorageError, match="^sync_transport_staging_budget$"):
            host.stage_space(0)
        quota["total"] = 0
        assert host.stage_budget == host.blobs.budget_bytes == 0
        with pytest.raises(SyncStorageError, match="^sync_transport_staging_budget$"):
            host.stage_space(0)
        quota["total"] = 128 * 1024 + 1
        host.stage_space(0)
