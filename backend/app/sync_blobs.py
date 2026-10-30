"""Private, encrypted and resumable V3 blob staging; no business database locks.

The host owns the root and current workspace/group authorization. One host owns
each root. Filenames are derived locally; no path ever comes from the wire.
As with CredentialStore, another process with the same UID is outside the local
file protection boundary.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import threading
from typing import Callable, Iterator
import uuid

from .content_resources import ensure_capacity
from .sync_canonical import MAX_SAFE_INTEGER, encode, parse
from .sync_storage import PayloadCipher, SyncStorageError


def _fail(code: str):
    raise SyncStorageError("sync_blob_" + code)


def _digest(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _integer(value, minimum=0):
    return type(value) is int and minimum <= value <= MAX_SAFE_INTEGER


def _identity(value):
    return type(value) is str and bool(value)


def _sealed_size(length):
    # Fernet's authenticated token, including its base64 representation.
    return 4 * ((57 + (length // 16 + 1) * 16 + 2) // 3)


def _allocated(length):
    return ((length + 4095) // 4096) * 4096


@dataclass(frozen=True)
class _Entry:
    group: str
    descriptor: dict
    manifest: dict
    prefix: str
    metadata: bytes

    @property
    def count(self):
        return len(self.manifest["chunk_hashes"])

    def length(self, index):
        return min(self.manifest["chunk_bytes"], self.descriptor["byte_length"] - index * self.manifest["chunk_bytes"])

    def chunk_name(self, index):
        return f"{self.prefix}.chunk.{index}"

    def marker(self):
        return encode(dict(manifest_digest=hashlib.sha256(self.metadata).hexdigest(),
                           sha256=self.descriptor["sha256"], byte_length=self.descriptor["byte_length"]))

    def reservation(self):
        # Reserve the entire declaration before accepting it. Include allocation
        # rounding, metadata, completion and one atomic replacement in flight.
        sizes = [_allocated(_sealed_size(len(self.metadata))),
                 _allocated(_sealed_size(len(self.marker())))]
        temporary = max(sizes)
        if self.count:
            ordinary = _allocated(_sealed_size(self.manifest["chunk_bytes"]))
            sizes.extend([ordinary * (self.count - 1), _allocated(_sealed_size(self.length(self.count - 1)))])
            temporary = max(temporary, ordinary)
        return sum(sizes) + temporary + 4096


class BlobStore:
    def __init__(self, root: Path, cipher: PayloadCipher, *, budget_bytes: int | Callable[[], int],
                 chunk_bytes=256 * 1024, authorize: Callable[[str, str, dict], None]):
        if not _integer(chunk_bytes, 1) or chunk_bytes > 256 * 1024 or not callable(authorize):
            _fail("configuration")
        self.root, self.cipher = Path(root).absolute(), cipher
        self.budget_bytes, self.chunk_bytes, self.authorize = budget_bytes, chunk_bytes, authorize
        self._lock = threading.RLock()
        self._entries: dict[tuple[str, str], _Entry] = {}
        try:
            self.root.mkdir(mode=0o700)
        except FileExistsError:
            pass
        except OSError:
            _fail("storage")
        with self._directory() as fd:
            # An acknowledged local discard is a durable intent. Finish it
            # before accepting new transfers, even if the manifest was removed.
            for name in os.listdir(fd):
                if name.endswith('.discard'):
                    value=parse(self.cipher.open(self._read(fd,name)))
                    if type(value) is not dict or set(value)!={'version','group_id','descriptor','manifest'} or value['version']!=1:_fail('corrupt')
                    entry=self._validate(value['group_id'],value['descriptor'],value['manifest'])
                    if name!=entry.prefix+'.discard':_fail('corrupt')
                    self._discard_files(fd,entry.prefix)
            for name in os.listdir(fd):
                self._stat(fd, name)
                if not re.fullmatch(r"[a-f0-9]{64}\.(?:manifest|complete|discard|chunk\.[0-9]+|tmp\.[a-f0-9]{32})", name):
                    _fail("unsafe_path")
                if name.endswith(".manifest"):
                    try:
                        value = parse(self.cipher.open(self._read(fd, name)))
                        if type(value) is not dict or set(value) != {"version", "group_id", "descriptor", "manifest"} or value["version"] != 1:
                            _fail("corrupt")
                        entry = self._validate(value["group_id"], value["descriptor"], value["manifest"])
                        if name != entry.prefix + ".manifest":
                            _fail("corrupt")
                    except (ValueError, TypeError, KeyError, SyncStorageError):
                        _fail("corrupt")
                    self._entries[(entry.group, entry.descriptor["sha256"])] = entry

    @property
    def budget_bytes(self):
        budget = self._budget_bytes() if callable(self._budget_bytes) else self._budget_bytes
        if not _integer(budget):
            _fail("configuration")
        return budget

    @budget_bytes.setter
    def budget_bytes(self, value):
        if not callable(value) and not _integer(value):
            _fail("configuration")
        self._budget_bytes = value

    @contextmanager
    def _directory(self):
        fd = None
        try:
            # Reject a symlink even in the supplied host path's ancestors.
            if any(stat.S_ISLNK(path.lstat().st_mode) for path in (self.root, *self.root.parents)):
                _fail("unsafe_path")
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
            self._private(os.fstat(fd), directory=True)
            yield fd
        except OSError as error:
            _fail("space" if error.errno in {errno.ENOSPC, errno.EDQUOT} else "storage")
        finally:
            if fd is not None:
                os.close(fd)

    @staticmethod
    def _private(info, *, directory=False):
        valid_kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if (not valid_kind or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600)
                or hasattr(os, "geteuid") and info.st_uid != os.geteuid()
                or not directory and info.st_nlink != 1):
            _fail("unsafe_path")

    def _stat(self, fd, name):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        self._private(info)
        return info

    def _read(self, fd, name, limit=None):
        try:
            info = self._stat(fd, name)
        except FileNotFoundError:
            return None
        if limit is None:
            # Recovery must remain possible when disk quota shrinks. Bound
            # metadata by its stored size and current memory capacity instead.
            ensure_capacity(info.st_size)
            limit = info.st_size
        if info.st_size > limit:
            _fail("corrupt")
        handle = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=fd)
        with os.fdopen(handle, "rb") as source:
            self._private(os.fstat(source.fileno()))
            value = source.read(limit + 1)
        if len(value) > limit:
            _fail("corrupt")
        return value

    def _validate(self, group, descriptor, manifest):
        if not _identity(group):
            _fail("identity")
        if (type(descriptor) is not dict or set(descriptor) != {"sha256", "byte_length", "codec"}
                or not _digest(descriptor["sha256"]) or not _integer(descriptor["byte_length"])
                or type(descriptor["codec"]) is not str or descriptor["codec"] not in {"json", "raw"}):
            _fail("descriptor")
        if (type(manifest) is not dict or set(manifest) != {"sha256", "byte_length", "chunk_bytes", "chunk_hashes"}
                or manifest["sha256"] != descriptor["sha256"] or manifest["byte_length"] != descriptor["byte_length"]
                or not _integer(manifest["byte_length"]) or not _integer(manifest["chunk_bytes"], 1)
                or manifest["chunk_bytes"] > self.chunk_bytes or type(manifest["chunk_hashes"]) is not list
                or len(manifest["chunk_hashes"]) != (manifest["byte_length"] + manifest["chunk_bytes"] - 1) // manifest["chunk_bytes"]
                or any(not _digest(value) for value in manifest["chunk_hashes"])):
            _fail("manifest")
        # Own immutable copies rather than retaining mutable wire dictionaries.
        metadata = encode(dict(version=1, group_id=group, descriptor=descriptor, manifest=manifest))
        value = parse(metadata)
        prefix = hashlib.sha256(b"nautilus/blob-staging/3\0" + encode([group, descriptor["sha256"]])).hexdigest()
        return _Entry(group, value["descriptor"], value["manifest"], prefix, metadata)

    def _authorize(self, peer, group, descriptor):
        if not _identity(peer) or not _identity(group):
            _fail("unavailable")
        try:
            # Do not let a callback mutate the durable authorization context.
            self.authorize(peer, group, dict(descriptor))
        except Exception:
            _fail("unavailable")

    def _entry(self, peer, group, sha):
        if not _digest(sha) or not _identity(group):
            _fail("unavailable")
        entry = self._entries.get((group, sha))
        # Unknown and unauthorized hashes have the same result. Even an unknown
        # hash reaches the host's current authorization check before returning.
        self._authorize(peer, group, entry.descriptor if entry else dict(sha256=sha, byte_length=0, codec="raw"))
        if entry is None:
            _fail("unavailable")
        return entry

    def _capacity(self, fd, extra=None):
        entries = list(self._entries.values()) + ([extra] if extra else [])
        reserved = sum(entry.reservation() for entry in entries)
        actual = 0
        unexpected = 0
        prefixes = {entry.prefix for entry in entries}
        for name in os.listdir(fd):
            info = self._stat(fd, name)
            size = max(_allocated(info.st_size), getattr(info, "st_blocks", 0) * 512)
            actual += size
            if name[:64] not in prefixes or ".tmp." in name:
                unexpected += size
        budget = self.budget_bytes
        if reserved + unexpected > budget or actual > budget:
            _fail("budget")
        if shutil.disk_usage(self.root).free < max(0, reserved + unexpected - actual):
            _fail("space")

    def _atomic_write(self, fd, name, raw):
        encrypted = self.cipher.seal(raw)
        try:
            self._stat(fd, name)
        except FileNotFoundError:
            pass
        temporary = name[:64] + ".tmp." + uuid.uuid4().hex
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=fd)
        try:
            with os.fdopen(handle, "wb") as target:
                self._private(os.fstat(target.fileno()))
                target.write(encrypted)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        except OSError:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass
            raise

    def _remove_marker(self, fd, entry):
        name = entry.prefix + ".complete"
        try:
            self._stat(fd, name)
        except FileNotFoundError:
            return
        os.unlink(name, dir_fd=fd)
        os.fsync(fd)

    def _chunk(self, fd, entry, index):
        try:
            value = self._read(fd, entry.chunk_name(index), _sealed_size(entry.length(index)))
            if value is None:
                return None
            raw = self.cipher.open(value)
            if len(raw) != entry.length(index) or hashlib.sha256(raw).hexdigest() != entry.manifest["chunk_hashes"][index]:
                return None
            return raw
        except SyncStorageError as error:
            if str(error) in {"sync_cipher_invalid", "sync_blob_corrupt"}:
                return None
            raise

    def register(self, peer_id, group_id, descriptor, manifest):
        entry = self._validate(group_id, descriptor, manifest)
        self._authorize(peer_id, group_id, entry.descriptor)
        with self._lock, self._directory() as fd:
            key = (entry.group, entry.descriptor["sha256"])
            old = self._entries.get(key)
            if old:
                if old.metadata != entry.metadata:
                    _fail("manifest_collision")
                return
            self._capacity(fd, entry)
            self._atomic_write(fd, entry.prefix + ".manifest", entry.metadata)
            self._entries[key] = entry

    def missing(self, peer_id, group_id, sha) -> list[dict]:
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            with self._directory() as fd:
                ranges = []
                for index in range(entry.count):
                    if self._chunk(fd, entry, index) is None:
                        if ranges and ranges[-1]["last_index"] == index - 1:
                            ranges[-1]["last_index"] = index
                        else:
                            ranges.append(dict(first_index=index, last_index=index))
                if ranges:
                    self._remove_marker(fd, entry)
                return ranges

    def put(self, peer_id, group_id, sha, index, raw: bytes) -> None:
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            if not _integer(index) or index >= entry.count:
                _fail("index")
            if type(raw) is not bytes or len(raw) != entry.length(index) or hashlib.sha256(raw).hexdigest() != entry.manifest["chunk_hashes"][index]:
                _fail("chunk_mismatch")
            with self._directory() as fd:
                if self._chunk(fd, entry, index) == raw:
                    return
                self._capacity(fd)
                self._remove_marker(fd, entry)
                self._atomic_write(fd, entry.chunk_name(index), raw)

    def _verify(self, fd, entry):
        digest, length = hashlib.sha256(), 0
        for index in range(entry.count):
            raw = self._chunk(fd, entry, index)
            if raw is None:
                return False
            digest.update(raw)
            length += len(raw)
        return length == entry.descriptor["byte_length"] and digest.hexdigest() == entry.descriptor["sha256"]

    def verify(self, peer_id, group_id, sha) -> bool:
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            with self._directory() as fd:
                if not self._verify(fd, entry):
                    self._remove_marker(fd, entry)
                    return False
                if not self._complete(fd, entry):
                    self._capacity(fd)
                    self._atomic_write(fd, entry.prefix + ".complete", entry.marker())
                return True

    def _complete(self, fd, entry):
        try:
            value = self._read(fd, entry.prefix + ".complete", _sealed_size(len(entry.marker())))
            return value is not None and self.cipher.open(value) == entry.marker()
        except SyncStorageError as error:
            if str(error) in {"sync_cipher_invalid", "sync_blob_corrupt"}:
                return False
            raise

    def iter_bytes(self, peer_id, group_id, sha) -> Iterator[bytes]:
        # Check before returning an iterator, and recheck every yielded block so
        # cancellation/revocation does not retain a grant for a large transfer.
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            with self._directory() as fd:
                if not self._complete(fd, entry) or not self._verify(fd, entry):
                    self._remove_marker(fd, entry)
                    _fail("incomplete")

        def blocks():
            for index in range(entry.count):
                with self._lock:
                    current = self._entry(peer_id, group_id, sha)
                    with self._directory() as fd:
                        if current.metadata != entry.metadata or not self._complete(fd, entry):
                            _fail("incomplete")
                        raw = self._chunk(fd, entry, index)
                        if raw is None:
                            self._remove_marker(fd, entry)
                            _fail("incomplete")
                yield raw
        return blocks()

    def read_chunk(self, peer_id, group_id, sha, index) -> bytes:
        """Read one authenticated chunk without scanning earlier chunks.

        The persistent completion receipt proves that this declaration passed
        whole-blob verification. Every random read rechecks that receipt and
        the selected chunk's authenticated bytes, length and manifest digest.
        """
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            if not _integer(index) or index >= entry.count:
                _fail("index")
            with self._directory() as fd:
                if not self._complete(fd, entry):
                    self._remove_marker(fd, entry)
                    _fail("unavailable")
                raw = self._chunk(fd, entry, index)
                if raw is None:
                    self._remove_marker(fd, entry)
                    _fail("integrity")
                return raw

    def _discard_files(self,fd,prefix):
        marker=prefix+'.discard'
        for name in os.listdir(fd):
            if name.startswith(prefix+'.') and name!=marker:
                self._stat(fd,name);os.unlink(name,dir_fd=fd)
        os.fsync(fd)
        os.unlink(marker,dir_fd=fd);os.fsync(fd)

    def _discard_entry(self,entry):
        with self._directory() as fd:
            self._atomic_write(fd,entry.prefix+'.discard',entry.metadata)
            self._discard_files(fd,entry.prefix)
        self._entries.pop((entry.group,entry.descriptor['sha256']),None)

    def local_files(self,group,sha):
        """Host recovery only; this is not a remote hash-probe operation."""
        if not _identity(group) or not _digest(sha):_fail('configuration')
        prefix=hashlib.sha256(b"nautilus/blob-staging/3\0"+encode([group,sha])).hexdigest()
        with self._lock,self._directory() as fd:
            return any(name.startswith(prefix+'.') for name in os.listdir(fd))

    def discard_local_copy(self,group,sha):
        """The trusted host has checked another durable copy already exists."""
        with self._lock:
            entry=self._entries.get((group,sha))
            if entry is None:
                if self.local_files(group,sha):_fail('corrupt')
                return
            self._discard_entry(entry)

    def discard_all_local_copies(self):
        """Host-only purge of refetchable staging, including partial chunks."""
        with self._lock:
            for entry in list(self._entries.values()):
                self._discard_entry(entry)

    def discard(self, peer_id, group_id, sha) -> None:
        with self._lock:
            entry = self._entry(peer_id, group_id, sha)
            self._discard_entry(entry)
