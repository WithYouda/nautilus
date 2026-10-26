"""Bounded V3 purge-state pages; the host supplies authorization and restriction.

Pages contain control facts only. A page cursor identifies an offset in one
immutable digest snapshot; changed state requires restarting from the first page.
The byte budget is the complete Rust wire envelope, excluding its 4-byte prefix.
"""
from __future__ import annotations

from copy import deepcopy
import inspect
import re

from .sync_canonical import MAX_SAFE_INTEGER, encode
from .sync_purge_ledger import _fence, _identity, _members, _receipt
from .sync_storage import SyncStorageError


MAX_FRAME_BYTES = 256 * 1024
_FIELDS = {"workspace_id", "state_digest", "devices", "edges", "fences", "receipts", "next_page"}
_KINDS = ("devices", "edges", "fences", "receipts")


def _fail(code):
    raise SyncStorageError("sync_purge_control_" + code)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _cursor(value):
    if type(value) is not str:
        _fail("cursor")
    match = re.fullmatch(r"([0-9a-f]{64}):([1-9][0-9]{0,15})", value)
    if match is None or int(match[2]) > MAX_SAFE_INTEGER:
        _fail("cursor")
    return match[1], int(match[2])


def _bytes(value):
    return len(encode(dict(major=3, minor=0, frame=dict(type="purge_state", data=value))))


def page(ledger, after=None, max_bytes=MAX_FRAME_BYTES):
    """Return one strict PurgeState dictionary or an explicit stale/limit error."""
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_FRAME_BYTES:
        _fail("limit")
    # The ledger's RLock makes the public reads one consistent control snapshot.
    # No business transaction or callback runs under this snapshot lock.
    with ledger._lock:
        members, fences = ledger.members(), []
        cursor = None
        while True:
            batch = ledger.fences(after=cursor, limit=256)
            fences.extend(batch["fences"])
            cursor = batch["next"]
            if cursor is None:
                break
        receipts, digest = ledger.receipts(), ledger.digest()
    start = 0
    if after is not None:
        previous, start = _cursor(after)
        if previous != digest:
            _fail("stale_page")
    records = [(kind, item) for kind, values in
               (("devices", members["devices"]), ("edges", members["edges"]),
                ("fences", fences), ("receipts", receipts)) for item in values]
    if start >= len(records) and after is not None:
        _fail("cursor")
    result = dict(workspace_id=ledger.workspace_id, state_digest=digest,
                  devices=[], edges=[], fences=[], receipts=[], next_page=None)
    if _bytes(result) > max_bytes:
        _fail("limit")
    accepted = None
    for index in range(start, len(records)):
        kind, item = records[index]
        result[kind].append(item)
        result["next_page"] = f"{digest}:{index + 1}" if index + 1 < len(records) else None
        if _bytes(result) <= max_bytes:
            accepted = deepcopy(result)
        else:
            # A final page may fit by omitting the cursor even when an earlier
            # prefix plus cursor did not. Stop only once even that cannot fit.
            result["next_page"] = None
            if _bytes(result) > max_bytes:
                break
    if accepted is None:
        _fail("record_limit")
    return accepted


def _validate(ledger, value):
    if (type(value) is not dict or set(value) != _FIELDS
            or value["workspace_id"] != ledger.workspace_id
            or not _hash(value["state_digest"])
            or any(type(value[kind]) is not list for kind in _KINDS)
            or any(not _identity(device) for device in value["devices"])):
        _fail("page")
    if value["next_page"] is not None:
        digest, _ = _cursor(value["next_page"])
        if digest != value["state_digest"] or not any(value[kind] for kind in _KINDS):
            _fail("page")
    if _bytes(value) > MAX_FRAME_BYTES:
        _fail("limit")
    # Devices precede edges on the wire, so edge endpoints can be on a previous
    # page. The receiving ledger must already know every endpoint.
    members = _members(dict(devices=sorted(set(ledger.members()["devices"]) | set(value["devices"])),
                            edges=value["edges"]))
    fences = [_fence(item, ledger.workspace_id) for item in value["fences"]]
    receipts = [_receipt(item) for item in value["receipts"]]
    return members, fences, receipts


def merge_page(ledger, value, restrict_callback):
    """Persist fences and synchronously restrict before importing any receipt.

    The callback must raise on failure. Its durable restriction/cleanup is owned
    by the host; an exception leaves the fence durable for recovery and retry.
    The return value is the resulting local control digest.
    """
    if not callable(restrict_callback):
        _fail("restriction_callback")
    members, fences, receipts = _validate(ledger, value)
    ledger.merge_members(members)
    for fence in fences:
        accepted = ledger.accept_fence(fence)
        outcome = restrict_callback(accepted)
        if inspect.isawaitable(outcome):
            if inspect.iscoroutine(outcome):
                outcome.close()
            _fail("restriction_callback")
    known = set(ledger.members()["devices"])
    for item in receipts:
        fence = ledger.get_fence(item["purge_id"])
        if fence is None:
            _fail("unknown_fence")
        if item["device_id"] not in known or item["device_id"] not in fence["target_devices"]:
            _fail("receipt_target")
    # Local echoes may be stale. They never enter the remote receipt writer,
    # create local facts, or prevent newer checked local results from flowing.
    ledger.merge_receipts([item for item in receipts if item["device_id"] != ledger.device_id])
    return ledger.digest()
