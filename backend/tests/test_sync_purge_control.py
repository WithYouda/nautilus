"""Synthetic purge-control paging and durable restriction-before-receipt order."""
from copy import deepcopy

import pytest

from app.sync_canonical import encode
from app.sync_purge_control import MAX_FRAME_BYTES, merge_page, page
from app.sync_purge_ledger import Ledger
from app.sync_storage import SyncStorageError


def ledger(tmp_path, device):
    return Ledger(tmp_path / device, "workspace", device)


def fence(identity="purge-1", devices=None):
    return dict(purge_id=identity, workspace_id="workspace", initiator_device_id="A",
                target_roots=[dict(kind="material", object_id="synthetic-root-" + identity)],
                closure_rule_version=1, confirmed_scope_digest="f" * 64,
                target_devices=devices or ["A", "B"], created_at="synthetic-time")


def payload_bytes(value):
    return len(encode(dict(major=3, minor=0, frame=dict(type="purge_state", data=value))))


def transfer(source, target, callback, max_bytes=MAX_FRAME_BYTES):
    after, pages = None, []
    while True:
        value = page(source, after, max_bytes)
        pages.append(value)
        merge_page(target, value, callback)
        after = value["next_page"]
        if after is None:
            return pages


def test_categorized_pages_are_bounded_stable_complete_and_can_be_merged(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    for index in range(16):
        a.record_pair("peer-" + str(index), "pair-" + str(index))
    a.record_pair("B", "pair-ab")
    for index in range(6):
        identity = "purge-" + str(index)
        a.accept_fence(fence(identity))
        a.record_local_receipt(identity, "restricted")
    observed = []
    pages = transfer(a, b, lambda value: observed.append(value["purge_id"]), max_bytes=1100)
    assert len(pages) > 3
    assert all(payload_bytes(value) <= 1100 for value in pages)
    flattened = {kind: [item for value in pages for item in value[kind]]
                 for kind in ("devices", "edges", "fences", "receipts")}
    assert flattened["devices"] == a.members()["devices"]
    assert flattened["edges"] == a.members()["edges"]
    assert flattened["fences"] == a.fences()["fences"]
    assert flattened["receipts"] == a.receipts()
    assert observed == ["purge-" + str(index) for index in range(6)]
    assert a.digest() == b.digest()
    assert page(a, max_bytes=1100) == pages[0]
    assert set(b.status("purge-1")["devices"].values()) == {"pending", "restricted"}


def test_cursor_binds_snapshot_and_changed_membership_requires_restart(tmp_path):
    a = ledger(tmp_path, "A")
    a.record_pair("B", "pair-ab")
    a.accept_fence(fence())
    first = page(a, max_bytes=600)
    assert first["next_page"] is not None
    a.record_pair("C", "pair-bc")
    with pytest.raises(SyncStorageError, match="stale_page"):
        page(a, first["next_page"], max_bytes=600)
    assert page(a, max_bytes=600)["state_digest"] == a.digest()
    for cursor in ("", "bad", "f" * 64 + ":0", "f" * 64 + ":9007199254740992"):
        with pytest.raises(SyncStorageError, match="cursor"):
            page(a, cursor)


def test_inventory_receipts_and_restriction_callbacks_eventually_converge(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    a.record_pair("B", "pair-ab")
    b.record_pair("A", "pair-ab")
    a.accept_fence(fence())
    b.accept_fence(fence())
    a.record_local_receipt("purge-1", "erased")
    b.record_local_receipt("purge-1", "erased")
    def checked(target):
        def restrict(value):
            assert target.get_fence(value["purge_id"]) == value
            target.record_local_receipt(value["purge_id"], "erased")
        return restrict
    transfer(b, a, checked(a))
    transfer(a, b, checked(b))
    assert a.digest() == b.digest()
    assert a.status("purge-1")["complete"]
    assert b.status("purge-1")["complete"]
    assert merge_page(a, page(b), checked(a)) == a.digest()


def test_callback_failure_leaves_fence_durable_but_imports_no_receipt(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    b.accept_fence(fence())
    b.record_local_receipt("purge-1", "erased")
    def failure(value):
        assert a.get_fence(value["purge_id"]) is not None
        raise SyncStorageError("synthetic_restriction_failed")
    with pytest.raises(SyncStorageError, match="synthetic_restriction_failed"):
        merge_page(a, page(b), failure)
    resumed = ledger(tmp_path, "A")
    assert resumed.get_fence("purge-1") is not None
    assert resumed.receipts() == []
    assert not resumed.status("purge-1")["complete"]
    def restricted(value):
        resumed.record_local_receipt(value["purge_id"], "restricted")
    merge_page(resumed, page(b), restricted)
    assert resumed.status("purge-1")["devices"] == dict(A="restricted", B="erased")


def test_remote_cannot_report_local_erasure_or_change_local_status(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    b.accept_fence(fence())
    b.merge_receipts([dict(purge_id="purge-1", device_id="A", status="erased")])
    calls = []
    merge_page(a, page(b), lambda value: calls.append(value["purge_id"]))
    assert calls == ["purge-1"]
    assert a.get_fence("purge-1") is not None
    assert a.receipts() == []
    assert not a.status("purge-1")["complete"]
    a.record_local_receipt("purge-1", "restricted")
    merge_page(a, page(b), lambda _: None)
    assert a.receipts() == [dict(purge_id="purge-1", device_id="A", status="restricted")]


def test_old_local_restricted_echo_does_not_block_erased_receipt_forwarding(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    a.accept_fence(fence())
    b.accept_fence(fence())
    b.merge_receipts([dict(purge_id="purge-1", device_id="A", status="restricted")])
    b.record_local_receipt("purge-1", "erased")
    old = page(b)
    a.record_local_receipt("purge-1", "erased")
    merge_page(a, old, lambda _: None)
    assert a.status("purge-1")["complete"]
    transfer(a, b, lambda _: None)
    assert b.status("purge-1")["complete"]
    assert a.digest() == b.digest()


def test_receipts_without_a_received_fence_are_rejected(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    b.accept_fence(fence())
    b.record_local_receipt("purge-1", "erased")
    value = page(b)
    value["fences"] = []
    with pytest.raises(SyncStorageError, match="unknown_fence"):
        merge_page(a, value, lambda _: pytest.fail("no fence to restrict"))
    assert a.receipts() == []
    assert a.get_fence("purge-1") is None


def test_forwarded_third_device_receipt_and_new_holder_reopen_complete_status(tmp_path):
    a, b, c = [ledger(tmp_path, device) for device in "ABC"]
    a.accept_fence(fence())
    b.accept_fence(fence())
    a.record_local_receipt("purge-1", "erased")
    b.record_local_receipt("purge-1", "erased")
    transfer(b, a, lambda _: None)
    assert a.status("purge-1")["complete"]
    b.record_pair("C", "pair-bc")
    c.accept_fence(fence(devices=["A", "B", "C"]))
    c.record_local_receipt("purge-1", "erased")
    transfer(c, b, lambda _: None)
    transfer(b, a, lambda _: None)
    assert a.status("purge-1")["complete"]
    assert a.status("purge-1")["devices"]["C"] == "erased"
    b.record_pair("D", "pair-bd")
    transfer(b, a, lambda _: None)
    assert a.status("purge-1")["devices"]["D"] == "pending"
    assert not a.status("purge-1")["complete"]


def test_single_oversize_record_and_header_fail_explicitly(tmp_path):
    a = ledger(tmp_path, "A")
    value = fence()
    value["target_roots"][0]["object_id"] = "synthetic-root-" * 500
    a.accept_fence(value)
    first = page(a, max_bytes=600)
    assert first["next_page"] is not None
    with pytest.raises(SyncStorageError, match="record_limit"):
        page(a, first["next_page"], max_bytes=600)
    for budget in (True, 0, MAX_FRAME_BYTES + 1):
        with pytest.raises(SyncStorageError, match="limit"):
            page(a, max_bytes=budget)
    with pytest.raises(SyncStorageError, match="limit"):
        page(a, max_bytes=1)


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(body="forbidden"),
    lambda value: value.update(workspace_id="other"),
    lambda value: value.update(state_digest="invalid"),
    lambda value: value.update(devices=[""]),
    lambda value: value.update(edges=[dict(left="A", right="B", pairing_id="p", active=True, reporter="B", secret="bad")]),
    lambda value: value.update(receipts=[dict(purge_id="p", device_id="B", status="unreachable")]),
    lambda value: value.update(next_page="bad"),
])
def test_strict_page_validation_rejects_unsupported_control_records(tmp_path, mutation):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    value = deepcopy(page(b))
    mutation(value)
    original = a.digest()
    with pytest.raises(SyncStorageError):
        merge_page(a, value, lambda _: pytest.fail("invalid page must not reach restrictions"))
    assert a.digest() == original


def test_async_restriction_is_not_silently_treated_as_completed(tmp_path):
    a, b = [ledger(tmp_path, device) for device in "AB"]
    b.accept_fence(fence())
    b.record_local_receipt("purge-1", "erased")
    async def asynchronous(_):
        pytest.fail("callback must be synchronously executed")
    with pytest.raises(SyncStorageError, match="restriction_callback"):
        merge_page(a, page(b), asynchronous)
    assert a.get_fence("purge-1") is not None
    assert a.receipts() == []
