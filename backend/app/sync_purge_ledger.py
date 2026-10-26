"""Durable V3 purge control facts, independent of business databases/backups.

The trusted host supplies a private, single-writer root outside business backup
and restore paths. Membership is historical holder information, never a network
grant. The coordinator, not this ledger, restricts access and checks erasure.
Only IDs, closure rules, digests, membership and receipts are stored here.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import errno
import hashlib
import os
from pathlib import Path
import re
import stat
import threading
import uuid

from .sync_canonical import encode, parse
from .sync_storage import SyncStorageError


_FILE = "ledger.json"
_FENCE_FIELDS = {"purge_id", "workspace_id", "initiator_device_id", "target_roots",
                 "closure_rule_version", "confirmed_scope_digest", "target_devices", "created_at"}
_EDGE_FIELDS = {"left", "right", "pairing_id", "active", "reporter"}
_RECEIPT_FIELDS = {"purge_id", "device_id", "status"}
_STATUSES = {"pending", "restricted", "failed", "erased"}


def _fail(code):
    raise SyncStorageError("sync_purge_" + code)


def _identity(value):
    if type(value) is not str or not value:
        return False
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError:
        return False
    return True


def _identities(value):
    return type(value) is list and all(_identity(item) for item in value)


def _edge_key(edge):
    return edge["left"], edge["right"], edge["pairing_id"], edge["reporter"]


def _members(value):
    if (type(value) is not dict or set(value) != {"devices", "edges"}
            or not _identities(value["devices"]) or type(value["edges"]) is not list):
        _fail("members")
    devices, edges = set(value["devices"]), {}
    for item in value["edges"]:
        if (type(item) is not dict or set(item) != _EDGE_FIELDS
                or any(not _identity(item[key]) for key in ("left", "right", "pairing_id", "reporter"))
                or type(item["active"]) is not bool or item["left"] == item["right"]
                or item["reporter"] not in {item["left"], item["right"]}
                or item["left"] not in devices or item["right"] not in devices):
            _fail("members")
        edge = dict(item)
        edge["left"], edge["right"] = sorted((edge["left"], edge["right"]))
        key = _edge_key(edge)
        # Replayed active announcements cannot undo an observed revocation.
        if key in edges:
            edge["active"] = edge["active"] and edges[key]["active"]
        edges[key] = edge
    return dict(devices=sorted(devices), edges=[edges[key] for key in sorted(edges)])


def _fence(value, workspace):
    if (type(value) is not dict or set(value) not in (_FENCE_FIELDS, _FENCE_FIELDS | {'legacy_origin'})
            or any(not _identity(value[key]) for key in
                   ("purge_id", "workspace_id", "initiator_device_id", "created_at"))
            or value["workspace_id"] != workspace
            or type(value["closure_rule_version"]) is not int or value["closure_rule_version"] != 1
            or type(value["confirmed_scope_digest"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["confirmed_scope_digest"]) is None
            or type(value["target_roots"]) is not list or not value["target_roots"]
            or not _identities(value["target_devices"]) or not value["target_devices"]):
        _fail("fence")
    if 'legacy_origin' in value and value['legacy_origin'] is not True:
        _fail("fence")
    roots = set()
    for item in value["target_roots"]:
        if (type(item) is not dict or set(item) != {"kind", "object_id"}
                or not _identity(item["kind"]) or not _identity(item["object_id"])):
            _fail("fence")
        roots.add((item["kind"], item["object_id"]))
    result = deepcopy(value)
    result["target_roots"] = [dict(kind=kind, object_id=identity) for kind, identity in sorted(roots)]
    result["target_devices"] = sorted(set(value["target_devices"]))
    # Catch non-UTF-8 identities before touching storage.
    try:
        encode(result)
    except (ValueError, UnicodeError):
        _fail("fence")
    return result


def _receipt(value):
    if (type(value) is not dict or set(value) != _RECEIPT_FIELDS
            or not _identity(value["purge_id"]) or not _identity(value["device_id"])
            or type(value["status"]) is not str or value["status"] not in _STATUSES):
        _fail("receipt")
    return dict(value)


def _receipt_status(previous, incoming):
    if previous == "erased" or incoming == "erased":
        return "erased"
    if incoming == "pending" and previous in {"restricted", "failed"}:
        return previous
    # A checked failure and a later checked restriction/retry can replace each
    # other. Neither means erasure; clocks never choose the winner.
    return incoming


class Ledger:
    """One RLock-protected host writer; no transport, callbacks or SQL access."""

    def __init__(self, root: Path, workspace_id: str, device_id: str):
        if not _identity(workspace_id) or not _identity(device_id):
            _fail("identity")
        self.root = Path(root).absolute()
        self.workspace_id, self.device_id = workspace_id, device_id
        self._lock = threading.RLock()
        self._uncertain = False
        try:
            self._check_ancestors()
            try:
                self.root.mkdir(mode=0o700)
                created = True
            except FileExistsError:
                created = False
            if created:
                parent = os.open(self.root.parent, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
            with self._directory() as directory:
                for name in os.listdir(directory):
                    self._stat(directory, name)
                    if name != _FILE and re.fullmatch(r"ledger\.tmp\.[0-9a-f]{32}", name) is None:
                        _fail("unsafe_path")
                raw = self._read(directory)
                if raw is None:
                    self._state = dict(version=1, workspace_id=workspace_id, device_id=device_id,
                                       members=dict(devices=[device_id], edges=[]), fences=[], receipts=[])
                    self._write(directory, self._state)
                else:
                    self._state = self._load(raw)
                # Only unacknowledged temporary replacements can remain after
                # process death. The committed snapshot is authoritative.
                stale = [name for name in os.listdir(directory) if name != _FILE]
                for name in stale:
                    os.unlink(name, dir_fd=directory)
                if stale:
                    os.fsync(directory)
        except OSError as error:
            self._storage_error(error)

    @staticmethod
    def _storage_error(error):
        _fail("space" if error.errno in {errno.ENOSPC, errno.EDQUOT} else "storage")

    def _check_ancestors(self):
        if any(stat.S_ISLNK(path.lstat().st_mode) for path in self.root.parents):
            _fail("unsafe_path")

    @staticmethod
    def _private(info, *, directory=False):
        kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if (not kind or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
                or hasattr(os, "geteuid") and info.st_uid != os.geteuid()
                or not directory and info.st_nlink != 1):
            _fail("unsafe_path")

    @contextmanager
    def _directory(self):
        directory = None
        try:
            self._check_ancestors()
            self._private(self.root.lstat(), directory=True)
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
            self._private(os.fstat(directory), directory=True)
            yield directory
        except OSError as error:
            self._storage_error(error)
        finally:
            if directory is not None:
                os.close(directory)

    def _stat(self, directory, name):
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        self._private(info)
        return info

    def _read(self, directory):
        try:
            self._stat(directory, _FILE)
        except FileNotFoundError:
            return None
        handle = os.open(_FILE, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=directory)
        with os.fdopen(handle, "rb") as source:
            self._private(os.fstat(source.fileno()))
            return source.read()

    def _write(self, directory, state):
        raw = encode(state)
        try:
            self._stat(directory, _FILE)
        except FileNotFoundError:
            pass
        temporary = "ledger.tmp." + uuid.uuid4().hex
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                         0o600, dir_fd=directory)
        renamed = False
        try:
            with os.fdopen(handle, "wb") as target:
                self._private(os.fstat(target.fileno()))
                target.write(raw)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, _FILE, src_dir_fd=directory, dst_dir_fd=directory)
            renamed = True
            os.fsync(directory)
        except BaseException:
            if renamed:
                # Rename succeeded but its durability is uncertain. Do not
                # acknowledge or overwrite it using the previous memory image.
                self._uncertain = True
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass
            raise

    def _load(self, raw):
        try:
            value = parse(raw)
            if (type(value) is not dict or set(value) !=
                    {"version", "workspace_id", "device_id", "members", "fences", "receipts"}
                    or type(value["version"]) is not int or value["version"] != 1
                    or value["workspace_id"] != self.workspace_id or value["device_id"] != self.device_id
                    or type(value["fences"]) is not list or type(value["receipts"]) is not list):
                _fail("corrupt")
            members = _members(value["members"])
            known = set(members["devices"])
            if self.device_id not in known:
                _fail("corrupt")
            fences, receipts = {}, {}
            for item in value["fences"]:
                fence = _fence(item, self.workspace_id)
                if (fence["purge_id"] in fences or not known.issubset(fence["target_devices"])
                        or not set(fence["target_devices"]).issubset(known)
                        or (not fence.get("legacy_origin") and fence["initiator_device_id"] not in known)):
                    _fail("corrupt")
                fences[fence["purge_id"]] = fence
            for item in value["receipts"]:
                receipt = _receipt(item)
                key = receipt["purge_id"], receipt["device_id"]
                if (key in receipts or key[0] not in fences
                        or key[1] not in fences[key[0]]["target_devices"]):
                    _fail("corrupt")
                receipts[key] = receipt
            normalized = dict(version=1, workspace_id=self.workspace_id, device_id=self.device_id,
                              members=members, fences=[fences[key] for key in sorted(fences)],
                              receipts=[receipts[key] for key in sorted(receipts)])
            if normalized != value:
                _fail("corrupt")
            return normalized
        except (ValueError, TypeError, KeyError, UnicodeError, SyncStorageError):
            _fail("corrupt")

    def _ready(self):
        if self._uncertain:
            _fail("reopen_required")

    def _commit(self, state):
        self._ready()
        if state == self._state:
            return
        with self._directory() as directory:
            self._write(directory, state)
        self._state = state

    @staticmethod
    def _expand(state):
        devices = set(state["members"]["devices"])
        for fence in state["fences"]:
            fence["target_devices"] = sorted(set(fence["target_devices"]) | devices)

    def record_pair(self, peer_id, pairing_id, active=True):
        """Trusted host reports its own double-confirmed pairing or revocation."""
        if (not _identity(peer_id) or peer_id == self.device_id or not _identity(pairing_id)
                or type(active) is not bool):
            _fail("members")
        with self._lock:
            self._ready()
            state = deepcopy(self._state)
            members = state["members"]
            members["devices"] = sorted(set(members["devices"]) | {peer_id})
            left, right = sorted((peer_id, self.device_id))
            edge = dict(left=left, right=right, pairing_id=pairing_id, active=active, reporter=self.device_id)
            edges = {_edge_key(item): item for item in members["edges"]}
            if active:
                for old in edges.values():
                    if (old["left"], old["right"], old["reporter"]) == (left, right, self.device_id):
                        old["active"] = False
            edges[_edge_key(edge)] = edge
            members["edges"] = [edges[key] for key in sorted(edges)]
            self._expand(state)
            self._commit(state)
            return deepcopy(members)

    def members(self):
        with self._lock:
            self._ready()
            return deepcopy(self._state["members"])

    def merge_members(self, records):
        """Merge graph facts from an already authorized peer; grant nothing."""
        incoming = _members(records)
        with self._lock:
            self._ready()
            state = deepcopy(self._state)
            members = state["members"]
            members["devices"] = sorted(set(members["devices"]) | set(incoming["devices"]))
            edges = {_edge_key(item): item for item in members["edges"]}
            for item in incoming["edges"]:
                if item["reporter"] == self.device_id:
                    continue
                key = _edge_key(item)
                item["active"] = item["active"] and edges.get(key, item)["active"]
                edges[key] = item
            members["edges"] = [edges[key] for key in sorted(edges)]
            self._expand(state)
            self._commit(state)
            return deepcopy(members)

    def accept_fence(self, fence):
        incoming = _fence(fence, self.workspace_id)
        with self._lock:
            self._ready()
            state = deepcopy(self._state)
            fences = {item["purge_id"]: item for item in state["fences"]}
            previous = fences.get(incoming["purge_id"])
            if previous is not None:
                if any(previous.get(key) != incoming.get(key) for key in (_FENCE_FIELDS | {"legacy_origin"}) - {"target_devices"}):
                    _fail("collision")
                incoming["target_devices"] = sorted(set(incoming["target_devices"]) | set(previous["target_devices"]))
            # A fence can reveal holders not yet present in the local graph.
            # A pre-Sync source device identifies the retained original decision;
            # it was never an authenticated transport member or erasure target.
            initiators = set() if incoming.get("legacy_origin") else {incoming["initiator_device_id"]}
            known = set(state["members"]["devices"]) | set(incoming["target_devices"]) | initiators
            state["members"]["devices"] = sorted(known)
            fences[incoming["purge_id"]] = incoming
            state["fences"] = [fences[key] for key in sorted(fences)]
            self._expand(state)
            self._commit(state)
            return deepcopy(incoming)

    def get_fence(self, purge_id):
        if not _identity(purge_id):
            _fail("identity")
        with self._lock:
            self._ready()
            return next((deepcopy(item) for item in self._state["fences"] if item["purge_id"] == purge_id), None)

    def fences(self, after=None, limit=64):
        """Lexical purge-ID cursor: {fences: [...], next: last_id | None}."""
        if after is not None and not _identity(after) or type(limit) is not int or not 1 <= limit <= 256:
            _fail("page")
        with self._lock:
            self._ready()
            values = [item for item in self._state["fences"] if after is None or item["purge_id"] > after]
            page = values[:limit]
            return dict(fences=deepcopy(page), next=page[-1]["purge_id"] if len(values) > limit else None)

    def digest(self):
        with self._lock:
            self._ready()
            control = {key: self._state[key] for key in ("members", "fences", "receipts")}
            return hashlib.sha256(encode(control)).hexdigest()

    def record_local_receipt(self, purge_id, status):
        """Record only the coordinator's completed local check, not erasure work."""
        with self._lock:
            self.merge_receipts([dict(purge_id=purge_id, device_id=self.device_id, status=status)])
            return next(item for item in self.receipts(purge_id) if item["device_id"] == self.device_id)

    def merge_receipts(self, receipts):
        """Already authorized forwarding may carry another target's S1 receipt."""
        if type(receipts) is not list:
            _fail("receipt")
        incoming = [_receipt(item) for item in receipts]
        with self._lock:
            self._ready()
            state = deepcopy(self._state)
            fences = {item["purge_id"]: item for item in state["fences"]}
            known = set(state["members"]["devices"])
            merged = {(item["purge_id"], item["device_id"]): item for item in state["receipts"]}
            for item in incoming:
                key = item["purge_id"], item["device_id"]
                if key[0] not in fences:
                    _fail("unknown_fence")
                if key[1] not in known or key[1] not in fences[key[0]]["target_devices"]:
                    _fail("receipt_target")
                previous = merged.get(key)
                item["status"] = _receipt_status(previous["status"] if previous else "pending", item["status"])
                merged[key] = item
            state["receipts"] = [merged[key] for key in sorted(merged)]
            self._commit(state)
            return deepcopy(state["receipts"])

    def receipts(self, purge_id=None):
        if purge_id is not None and not _identity(purge_id):
            _fail("identity")
        with self._lock:
            self._ready()
            return deepcopy([item for item in self._state["receipts"] if purge_id is None or item["purge_id"] == purge_id])

    def status(self, purge_id, reachable_devices=None):
        """Reachability is a current view and never replaces durable receipts."""
        if reachable_devices is not None:
            if (not isinstance(reachable_devices, (set, frozenset, list, tuple))
                    or any(not _identity(item) for item in reachable_devices)):
                _fail("members")
            reachable_devices = set(reachable_devices) | {self.device_id}
        with self._lock:
            fence = self.get_fence(purge_id)
            if fence is None:
                _fail("unknown_fence")
            receipts = {item["device_id"]: item["status"] for item in self.receipts(purge_id)}
            devices = {}
            for device in fence["target_devices"]:
                durable = receipts.get(device, "pending")
                devices[device] = ("unreachable" if durable != "erased" and reachable_devices is not None
                                   and device not in reachable_devices else durable)
            return dict(purge_id=purge_id, devices=devices,
                        complete=all(receipts.get(device) == "erased" for device in fence["target_devices"]))
