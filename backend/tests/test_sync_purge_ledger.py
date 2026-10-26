"""Synthetic holder graphs and durable purge control, without business data."""
from copy import deepcopy
import errno
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from app.sync_purge_ledger import Ledger
from app.sync_storage import SyncStorageError


def fence(purge_id="purge-1", targets=None):
    return dict(purge_id=purge_id, workspace_id="workspace", initiator_device_id="A",
                target_roots=[dict(kind="material", object_id="synthetic-root")], closure_rule_version=1,
                confirmed_scope_digest="c" * 64, target_devices=targets or ["A"], created_at="2026-10-25T12:00:00Z")


def open_ledger(tmp_path, device="A"):
    return Ledger(tmp_path / device, "workspace", device)


def receipt(device, status, purge_id="purge-1"):
    return dict(purge_id=purge_id, device_id=device, status=status)


def test_pair_graph_discovers_indirect_holder_and_reopens_completed_purge(tmp_path):
    a, b, c = [open_ledger(tmp_path, device) for device in "ABC"]
    a.record_pair("B", "pair-ab")
    b.record_pair("A", "pair-ab")
    b.record_pair("C", "pair-bc")
    c.record_pair("B", "pair-bc")
    assert a.accept_fence(fence())["target_devices"] == ["A", "B"]
    a.record_local_receipt("purge-1", "erased")
    a.merge_receipts([receipt("B", "erased")])
    assert a.status("purge-1")["complete"]

    a.merge_members(b.members())
    assert a.get_fence("purge-1")["target_devices"] == ["A", "B", "C"]
    assert a.status("purge-1") == dict(purge_id="purge-1", devices=dict(A="erased", B="erased", C="pending"), complete=False)
    assert a.status("purge-1", reachable_devices={"B"})["devices"]["C"] == "unreachable"
    b.accept_fence(a.get_fence("purge-1"))
    c.accept_fence(b.get_fence("purge-1"))
    c.record_local_receipt("purge-1", "restricted")
    b.merge_receipts(c.receipts())
    a.merge_receipts(b.receipts())
    assert a.status("purge-1")["devices"]["C"] == "restricted"
    c.record_local_receipt("purge-1", "erased")
    b.merge_receipts(c.receipts())
    a.merge_receipts(b.receipts())
    assert a.status("purge-1", reachable_devices=set())["complete"]
    assert set(a.status("purge-1", reachable_devices=set())["devices"].values()) == {"erased"}


def test_offline_and_revoked_holders_remain_targets_and_never_fake_completion(tmp_path):
    a, b = [open_ledger(tmp_path, device) for device in "AB"]
    a.record_pair("B", "pair-ab")
    b.record_pair("C", "pair-bc")
    a.merge_members(b.members())
    a.accept_fence(fence())
    a.record_local_receipt("purge-1", "erased")
    assert a.status("purge-1")["devices"] == dict(A="erased", B="pending", C="pending")
    a.record_pair("B", "pair-ab", active=False)
    view = a.status("purge-1", reachable_devices=set())
    assert view == dict(purge_id="purge-1", devices=dict(A="erased", B="unreachable", C="unreachable"), complete=False)
    assert a.members()["devices"] == ["A", "B", "C"]
    assert a.get_fence("purge-1")["target_devices"] == ["A", "B", "C"]
    assert a.receipts() == [receipt("A", "erased")]


def test_remote_membership_cannot_override_local_pair_or_replay_a_revocation(tmp_path):
    a, b = [open_ledger(tmp_path, device) for device in "AB"]
    a.record_pair("B", "pair-ab")
    b.merge_members(a.members())
    b.record_pair("A", "pair-ab")
    active = b.members()
    local = deepcopy(active)
    next(edge for edge in local["edges"] if edge["reporter"] == "A")["active"] = False
    a.merge_members(local)
    own = next(edge for edge in a.members()["edges"] if edge["reporter"] == "A")
    assert own["active"]
    b.record_pair("A", "pair-ab", active=False)
    a.merge_members(b.members())
    a.merge_members(active)
    assert not next(edge for edge in a.members()["edges"] if edge["reporter"] == "B")["active"]
    a.record_pair("B", "pair-ab", active=False)
    a.merge_members(active)
    assert not any(edge["active"] for edge in a.members()["edges"])
    a.record_pair("B", "pair-ab-new")
    assert [edge["pairing_id"] for edge in a.members()["edges"] if edge["active"]] == ["pair-ab-new"]
    assert a.members()["devices"] == ["A", "B"]


def test_new_fence_targets_expand_all_old_fences_without_losing_receipts(tmp_path):
    a = open_ledger(tmp_path)
    a.accept_fence(fence())
    a.record_local_receipt("purge-1", "erased")
    assert a.status("purge-1")["complete"]
    incoming = fence("purge-2", ["C"])
    incoming["initiator_device_id"] = "B"
    a.accept_fence(incoming)
    assert a.members()["devices"] == ["A", "B", "C"]
    assert a.get_fence("purge-1")["target_devices"] == ["A", "B", "C"]
    assert a.status("purge-1")["devices"] == dict(A="erased", B="pending", C="pending")
    assert a.accept_fence(fence())["target_devices"] == ["A", "B", "C"]
    assert a.receipts() == [receipt("A", "erased")]


def test_receipts_are_monotone_and_forwarded_without_using_device_clocks(tmp_path):
    a = open_ledger(tmp_path)
    a.accept_fence(fence(targets=["A", "B"]))
    a.merge_receipts([receipt("B", "restricted")])
    a.merge_receipts([receipt("B", "pending")])
    assert a.receipts() == [receipt("B", "restricted")]
    a.merge_receipts([receipt("B", "failed")])
    assert a.status("purge-1")["devices"]["B"] == "failed"
    a.merge_receipts([receipt("B", "pending"), receipt("B", "restricted"), receipt("B", "erased")])
    for old in ("pending", "restricted", "failed"):
        a.merge_receipts([receipt("B", old)])
    assert a.status("purge-1")["devices"]["B"] == "erased"
    a.record_local_receipt("purge-1", "failed")
    a.record_local_receipt("purge-1", "restricted")
    a.record_local_receipt("purge-1", "erased")
    assert a.record_local_receipt("purge-1", "failed") == receipt("A", "erased")
    assert a.status("purge-1")["complete"]


def test_unknown_fence_targets_bad_receipts_and_batches_do_not_claim_success(tmp_path):
    a = open_ledger(tmp_path)
    with pytest.raises(SyncStorageError, match="unknown_fence"):
        a.merge_receipts([receipt("B", "erased")])
    a.accept_fence(fence())
    original = a.digest()
    for invalid in (receipt("unknown", "erased"), receipt("A", "unreachable"),
                    dict(receipt("A", "erased"), created_at="old"), receipt("A", [])):
        with pytest.raises(SyncStorageError):
            a.merge_receipts([receipt("A", "erased"), invalid])
        assert a.receipts() == []
        assert a.digest() == original
        assert not a.status("purge-1")["complete"]


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(workspace_id="other"),
    lambda value: value.update(closure_rule_version=True),
    lambda value: value.update(closure_rule_version=2),
    lambda value: value.update(confirmed_scope_digest="C" * 64),
    lambda value: value.update(target_roots=[]),
    lambda value: value.update(target_roots=[dict(kind="material", object_id="root", body="forbidden")]),
    lambda value: value.update(target_roots=[dict(kind="", object_id="root")]),
    lambda value: value.update(target_devices=[]),
    lambda value: value.update(target_devices=[""]),
    lambda value: value.update(purge_id=""),
    lambda value: value.update(initiator_device_id=""),
    lambda value: value.update(created_at=""),
    lambda value: value.update(body="forbidden"),
])
def test_strict_s1_fence_rejects_unsafe_or_wrong_scope(tmp_path, mutation):
    a = open_ledger(tmp_path)
    value = fence()
    mutation(value)
    with pytest.raises(SyncStorageError, match="fence"):
        a.accept_fence(value)
    assert a.fences() == dict(fences=[], next=None)


@pytest.mark.parametrize("field,value", [
    ("workspace_id", "other"), ("initiator_device_id", "B"), ("created_at", "other-time"),
    ("confirmed_scope_digest", "a" * 64), ("target_roots", [dict(kind="material", object_id="other")]),
])
def test_fence_core_collision_rejected_without_expanding_members(tmp_path, field, value):
    a = open_ledger(tmp_path)
    accepted = a.accept_fence(fence())
    incoming = deepcopy(accepted)
    incoming.update(target_devices=["A", "C"])
    incoming[field] = value
    with pytest.raises(SyncStorageError, match="fence|collision"):
        a.accept_fence(incoming)
    assert a.get_fence("purge-1") == accepted
    assert a.members()["devices"] == ["A"]


def test_member_structure_unknown_fields_and_invalid_identity_rejected(tmp_path):
    a = open_ledger(tmp_path)
    edge = dict(left="A", right="B", pairing_id="pair", active=True, reporter="B")
    invalid = [dict(devices=["A", ""], edges=[]), dict(devices=["A"], edges=[edge]),
               dict(devices=["A", "B"], edges=[dict(edge, active="yes")]),
               dict(devices=["A", "B"], edges=[dict(edge, reporter="C")]),
               dict(devices=["A", "B"], edges=[dict(edge, secret="forbidden")]),
               dict(devices=["A", "B"], edges=[], grants=["B"])]
    for value in invalid:
        with pytest.raises(SyncStorageError, match="members"):
            a.merge_members(value)
    for peer, pair in (("", "pair"), ("A", "pair"), ("B", ""), ("\ud800", "pair")):
        with pytest.raises(SyncStorageError, match="members"):
            a.record_pair(peer, pair)
    assert a.members() == dict(devices=["A"], edges=[])


def test_reopen_pagination_normalization_digest_and_copies(tmp_path):
    a = open_ledger(tmp_path)
    a.record_pair("B", "pair-ab")
    for identity in ("purge-c", "purge-a", "purge-b"):
        value = fence(identity, ["B", "A", "A"])
        value["target_roots"] *= 2
        a.accept_fence(value)
    a.record_local_receipt("purge-a", "restricted")
    page = a.fences(limit=2)
    assert [item["purge_id"] for item in page["fences"]] == ["purge-a", "purge-b"]
    assert page["next"] == "purge-b"
    assert a.fences(after=page["next"], limit=2) == dict(fences=[a.get_fence("purge-c")], next=None)
    before = a.digest()
    page["fences"][0]["target_devices"].append("outside")
    a.members()["devices"].append("outside")
    a.receipts()[0]["status"] = "erased"
    assert a.digest() == before
    assert open_ledger(tmp_path).digest() == before
    assert len(a.get_fence("purge-a")["target_roots"]) == 1
    assert stat.S_IMODE(a.root.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in a.root.iterdir())
    for options in (dict(limit=0), dict(limit=True), dict(limit=257), dict(after="")):
        with pytest.raises(SyncStorageError, match="page"):
            a.fences(**options)


def test_converged_control_digest_does_not_depend_on_local_device_identity(tmp_path):
    a, b = [open_ledger(tmp_path, device) for device in "AB"]
    a.record_pair("B", "pair-ab")
    b.record_pair("A", "pair-ab")
    a.merge_members(b.members())
    b.merge_members(a.members())
    a.accept_fence(fence())
    b.accept_fence(a.get_fence("purge-1"))
    assert a.digest() == b.digest()


def test_storage_failure_does_not_advance_in_memory_or_overwrite_previous_snapshot(tmp_path, monkeypatch):
    a = open_ledger(tmp_path)
    a.accept_fence(fence())
    before = a.digest()
    actual = os.fsync
    def disk_full(handle):
        if stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError(errno.ENOSPC, "synthetic full disk")
        actual(handle)
    monkeypatch.setattr(os, "fsync", disk_full)
    with pytest.raises(SyncStorageError, match="space"):
        a.record_local_receipt("purge-1", "erased")
    assert a.digest() == before
    assert a.receipts() == []
    assert not a.status("purge-1")["complete"]
    monkeypatch.setattr(os, "fsync", actual)
    resumed = open_ledger(tmp_path)
    assert resumed.digest() == before
    resumed.record_local_receipt("purge-1", "erased")
    assert resumed.status("purge-1")["complete"]


def test_directory_fsync_failure_after_rename_requires_reopen_and_never_acknowledges(tmp_path, monkeypatch):
    a = open_ledger(tmp_path)
    a.accept_fence(fence())
    actual = os.fsync
    def fail_directory(handle):
        if stat.S_ISDIR(os.fstat(handle).st_mode):
            raise OSError(errno.EIO, "synthetic directory failure")
        actual(handle)
    monkeypatch.setattr(os, "fsync", fail_directory)
    with pytest.raises(SyncStorageError, match="storage"):
        a.record_local_receipt("purge-1", "erased")
    for operation in (a.digest, a.members, lambda: a.status("purge-1"), lambda: a.record_pair("B", "pair")):
        with pytest.raises(SyncStorageError, match="reopen_required"):
            operation()
    monkeypatch.setattr(os, "fsync", actual)
    assert open_ledger(tmp_path).receipts() == [receipt("A", "erased")]


@pytest.mark.parametrize("interrupt", [False, True])
def test_real_process_exit_keeps_acknowledged_fence_and_rejects_uncommitted_receipt(tmp_path, interrupt):
    root = tmp_path / "A"
    code = '''
import os, stat, sys
from pathlib import Path
from app.sync_purge_ledger import Ledger
ledger = Ledger(Path(sys.argv[1]), "workspace", "A")
ledger.record_pair("B", "pair-ab")
ledger.accept_fence(dict(purge_id="purge-1", workspace_id="workspace", initiator_device_id="A",
    target_roots=[dict(kind="material", object_id="synthetic-root")], closure_rule_version=1,
    confirmed_scope_digest="c"*64, target_devices=["A", "B"], created_at="synthetic-time"))
if sys.argv[2] == "interrupt":
    actual = os.fsync
    def exit_before_file_sync(handle):
        if stat.S_ISREG(os.fstat(handle).st_mode):
            os._exit(73)
        actual(handle)
    os.fsync = exit_before_file_sync
    ledger.record_local_receipt("purge-1", "erased")
else:
    ledger.record_local_receipt("purge-1", "erased")
os._exit(74)
'''
    environment = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    result = subprocess.run([sys.executable, "-c", code, str(root), "interrupt" if interrupt else "done"],
                            env=environment, capture_output=True, timeout=15)
    assert result.returncode == (73 if interrupt else 74), result.stderr.decode()
    resumed = open_ledger(tmp_path)
    assert resumed.members()["devices"] == ["A", "B"]
    assert resumed.get_fence("purge-1")["target_devices"] == ["A", "B"]
    assert resumed.receipts() == ([] if interrupt else [receipt("A", "erased")])
    assert list(root.iterdir()) == [root / "ledger.json"]


def test_corrupt_unknown_version_and_cross_identity_files_fail_closed(tmp_path):
    a = open_ledger(tmp_path)
    a.accept_fence(fence())
    path = a.root / "ledger.json"
    original = path.read_bytes()
    for raw in (b"{", b'{"version":1,"version":1}',
                original.replace(b'"version":1', b'"version":2'),
                original.replace(b'"workspace_id":"workspace"', b'"workspace_id":"other"'),
                original.replace(b'"receipts":[]', b'"receipts":[{"purge_id":"missing","device_id":"A","status":"erased"}]')):
        path.write_bytes(raw)
        with pytest.raises(SyncStorageError, match="corrupt"):
            open_ledger(tmp_path)
    path.write_bytes(original)
    with pytest.raises(SyncStorageError, match="corrupt"):
        Ledger(a.root, "workspace", "B")
    assert open_ledger(tmp_path).get_fence("purge-1") == a.get_fence("purge-1")


def test_private_directory_file_ownership_and_path_boundaries(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    root = tmp_path / "A"
    root.symlink_to(outside)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        open_ledger(tmp_path)
    root.unlink()
    root.mkdir(mode=0o755)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        open_ledger(tmp_path)
    root.chmod(0o700)
    a = open_ledger(tmp_path)
    path = root / "ledger.json"
    path.chmod(0o644)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        a.accept_fence(fence())
    assert a.get_fence("purge-1") is None
    path.chmod(0o600)
    path.unlink()
    target = outside / "untouched"
    target.write_bytes(b"untouched")
    path.symlink_to(target)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        a.accept_fence(fence())
    assert target.read_bytes() == b"untouched"
    path.unlink()
    target.chmod(0o600)
    os.link(target, path)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        a.accept_fence(fence())
    assert target.read_bytes() == b"untouched"
    path.unlink()
    nested = tmp_path / "linked"
    nested.symlink_to(outside)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        Ledger(nested / "child", "workspace", "A")
    assert not (outside / "child").exists()
    monkeypatch.setattr(os, "geteuid", lambda: os.getuid() + 1)
    with pytest.raises(SyncStorageError, match="unsafe_path"):
        open_ledger(tmp_path)


def test_legacy_source_is_not_a_transport_member_and_same_sql_copy_fences_converge(tmp_path):
    a, b = [open_ledger(tmp_path, device) for device in "AB"]
    original = fence("legacy-purge", ["A"]) | dict(legacy_origin=True, initiator_device_id="old-sql-device")
    a.accept_fence(original)
    b.accept_fence(original | dict(target_devices=["B"]))
    a.accept_fence(b.get_fence("legacy-purge"))
    b.accept_fence(a.get_fence("legacy-purge"))
    assert a.get_fence("legacy-purge") == b.get_fence("legacy-purge")
    assert a.members()["devices"] == ["A", "B"]
    assert a.status("legacy-purge")["devices"] == dict(A="pending", B="pending")
    a.record_local_receipt("legacy-purge", "erased")
    assert not a.status("legacy-purge")["complete"]
    b.record_local_receipt("legacy-purge", "erased")
    a.merge_receipts(b.receipts())
    assert a.status("legacy-purge")["complete"]
    reopened = open_ledger(tmp_path, "A")
    assert reopened.status("legacy-purge") == a.status("legacy-purge")
    with pytest.raises(SyncStorageError, match="collision"):
        a.accept_fence(original | dict(initiator_device_id="different-sql-origin"))
    with pytest.raises(SyncStorageError, match="fence"):
        a.accept_fence(original | dict(legacy_origin=False))
    with pytest.raises(SyncStorageError, match="collision"):
        a.accept_fence({key:value for key,value in original.items() if key != "legacy_origin"})
