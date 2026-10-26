"""Opt-in V3 transaction journal, not wired to production routes yet.

This module never imports a real database or enables a peer. Installation is an
explicit call on supplied Database objects. Domain adapters own payload filters
and projections; arbitrary SQL and model/tool commands are not recovery plans.
"""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken

from .db import Database
from .sync_canonical import MAX_SAFE_INTEGER, encode, parse, revision_id, normalize_revision


class SyncStorageError(RuntimeError):
    pass


SYNC_METADATA_TABLES = frozenset({
    "sync_schema_version", "sync_identity", "sync_group", "sync_journal",
    "sync_revision", "sync_head", "sync_payload", "sync_payload_use",
    "sync_apply_marker", "sync_inbox", "sync_cursor", "sync_sparse_range",
    "sync_object_owner", "sync_lineage", "sync_redaction", "sync_owner_map",
    "sync_receive_group", "sync_receive_blob", "sync_selected", "sync_reminder_fence", "sync_capture_scope",
    "sync_business_setting", "sync_settings_file_plan",
    "sync_local_group", "sync_local_apply_marker",
    "sync_event_origin", "sync_transport_manifest", "sync_transport_ack", "sync_transport_notify", "sync_transport_cache", "sync_transport_block",
    "sync_purge_applied",
    "sync_history_replacement", "sync_history_event",
    "sync_evidence_history_replacement", "sync_evidence_history_event",
    "sync_history_event_archive",
    "sync_evidence_continuation", "sync_object_replacement", "sync_purge_scope",
    "sync_history_alias",
    "sync_received_revision",
    "sync_legacy_active_timer", "sync_legacy_session_origin",
})
VERSION_TABLE_SQL = """CREATE TABLE sync_schema_version
            (version INTEGER PRIMARY KEY, sha256 TEXT NOT NULL)"""


def validate_sync_schema(connection: sqlite3.Connection) -> frozenset[str]:
    """Validate every named local metadata table; never ignore a sync_* prefix.

    Ciphertext rows are device-local implementation storage. Only the typed
    Change/blob protocol may export their decoded content; never raw SQL rows.
    """
    paths = sorted(Path(__file__).with_name("sync_migrations").glob("*.sql"))
    reference = sqlite3.connect(":memory:")
    try:
        reference.execute(VERSION_TABLE_SQL)
        expected_versions = {}
        for path in paths:
            sql = path.read_text(encoding="utf-8")
            reference.executescript(sql)
            expected_versions[int(path.name.split("_", 1)[0])] = hashlib.sha256(sql.encode()).hexdigest()
        expected = dict(reference.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
    finally:
        reference.close()
    actual = dict(connection.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND name GLOB 'sync_*'"))
    if set(expected) != SYNC_METADATA_TABLES or actual != expected:
        raise SyncStorageError("sync_metadata_schema_changed")
    if dict(connection.execute("SELECT version,sha256 FROM sync_schema_version")) != expected_versions:
        raise SyncStorageError("sync_migration_history")
    return SYNC_METADATA_TABLES


class PayloadCipher:
    """Use a device-local protected key supplied by the host's key store."""
    def __init__(self, key: bytes):
        self._cipher = Fernet(key)

    def seal(self, value: bytes) -> bytes:
        return self._cipher.encrypt(value)

    def open(self, value: bytes) -> bytes:
        try:
            return self._cipher.decrypt(value)
        except InvalidToken as exc:
            raise SyncStorageError("sync_cipher_invalid") from exc


def _hash(domain: bytes, value) -> str:
    return hashlib.sha256(domain + encode(value)).hexdigest()


def install_sync_schema(database: Database) -> None:
    """Separate, checksum-checked migration namespace. Never call from startup
    until live write/read gates and complete domain capture are enabled."""
    migrations = sorted(Path(__file__).with_name("sync_migrations").glob("*.sql"))
    with database._lock:
        if database.connection.in_transaction:
            raise SyncStorageError("sync_migration_inside_transaction")
        database.connection.execute("PRAGMA synchronous=FULL")
        database.connection.execute(VERSION_TABLE_SQL.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
        applied = {r[0]: r[1] for r in database.connection.execute("SELECT version,sha256 FROM sync_schema_version")}
        expected = {int(p.name.split("_", 1)[0]): p for p in migrations}
        if (set(applied) - set(expected) or sorted(expected) != list(range(1, len(expected)+1))
                or sorted(applied) != list(range(1, len(applied)+1))):
            raise SyncStorageError("sync_migration_history")
        for version, path in expected.items():
            sql = path.read_text(encoding="utf-8")
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if version in applied:
                if applied[version] != digest:
                    raise SyncStorageError("sync_migration_checksum")
                continue
            try:
                database.connection.executescript(
                    "BEGIN IMMEDIATE;\n" + sql +
                    f"\nINSERT INTO sync_schema_version VALUES ({version},'{digest}');\nCOMMIT;")
            except BaseException:
                database.connection.rollback()
                raise
        validate_sync_schema(database.connection)


@dataclass(frozen=True)
class Projection:
    """Prepared immutable revision plus typed, replayable local projection data.

    `data` is local adapter input (e.g. mapped owner), encrypted in recovery plan;
    `payload` is filtered cross-device content and must not contain local secrets.
    """
    adapter: str
    partition: str
    revision: dict
    payload: bytes
    data: dict


class ProjectionAdapter(Protocol):
    def validate(self, projection: Projection) -> None: ...
    def apply(self, connection: sqlite3.Connection, projection: Projection) -> None: ...


class SyncStore:
    def __init__(self, database: Database, cipher: PayloadCipher, *, workspace_id: str,
                 actor_id: str, device_id: str, partition: str):
        if not workspace_id or not actor_id or not device_id or partition not in {"main", "learning", "control"}:
            raise SyncStorageError("sync_identity_invalid")
        self.db, self.cipher = database, cipher
        self.workspace, self.actor, self.device, self.partition = workspace_id, actor_id, device_id, partition
        install_sync_schema(database)
        with database.transaction(immediate=True) as c:
            found = c.execute("SELECT workspace_id,actor_id,device_id,partition FROM sync_identity WHERE singleton=1").fetchone()
            wanted = (workspace_id, actor_id, device_id, partition)
            if found is not None and tuple(found) != wanted:
                raise SyncStorageError("sync_identity_mismatch")
            c.execute("INSERT OR IGNORE INTO sync_identity VALUES (1,?,?,?,?,1)", wanted)

    def next_seq(self) -> int:
        return self.db.fetchone("SELECT next_seq FROM sync_identity WHERE singleton=1")[0]

    def heads(self, kind: str, object_id: str) -> set[str]:
        return {r[0] for r in self.db.fetchall("SELECT revision_id FROM sync_head WHERE kind=? AND object_id=?", (kind, object_id))}

    def change(self, projection: Projection, group_id: str, seq: int) -> dict:
        r = normalize_revision(projection.revision)
        if r["workspace_id"] != self.workspace or projection.partition != self.partition:
            raise SyncStorageError("sync_workspace_mismatch")
        payload = r["payload"]
        if payload["sha256"] != hashlib.sha256(projection.payload).hexdigest() or payload["byte_length"] != len(projection.payload):
            raise SyncStorageError("sync_payload_mismatch")
        if payload["codec"] == "json":
            parse(projection.payload)
        elif payload["codec"] != "raw":
            raise SyncStorageError("sync_payload_codec")
        if not 1 <= seq < MAX_SAFE_INTEGER:
            raise SyncStorageError("sync_sequence_limit")
        return dict(actor_id=self.actor, partition=self.partition, seq=seq, group_id=group_id,
                    revision_id=revision_id(r), revision=r)

    def capture(self, connection: sqlite3.Connection, change: dict, payload: bytes) -> None:
        """Must be invoked inside the SAME transaction as adapter.apply()."""
        if connection is not self.db.connection or not connection.in_transaction:
            raise SyncStorageError("sync_capture_requires_business_transaction")
        r = change["revision"]
        if (change["actor_id"], change["partition"], r["workspace_id"]) != (self.actor, self.partition, self.workspace):
            raise SyncStorageError("sync_capture_identity")
        if connection.execute("SELECT next_seq FROM sync_identity WHERE singleton=1").fetchone()[0] != change["seq"]:
            raise SyncStorageError("sync_sequence_changed")
        rid = change["revision_id"]
        if rid != revision_id(r) or hashlib.sha256(payload).hexdigest() != r["payload"]["sha256"] or len(payload) != r["payload"]["byte_length"]:
            raise SyncStorageError("sync_capture_digest")
        for parent in r["parents"]:
            row = connection.execute("SELECT kind,object_id FROM sync_revision WHERE revision_id=?", (parent,)).fetchone()
            if row is None or tuple(row) != (r["kind"], r["object_id"]):
                raise SyncStorageError("sync_parent_missing_or_mismatched")
        connection.execute("INSERT INTO sync_journal VALUES (?,?,?,?,?,?,?,0)",
                           (self.actor, self.partition, change["seq"], change["group_id"], rid,
                            _hash(b"nautilus/change/3\0", change), self.cipher.seal(encode(change))))
        connection.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)",
                           (rid, r["kind"], r["object_id"], self.cipher.seal(encode(r))))
        connection.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)",
                           (r["payload"]["sha256"], len(payload), r["payload"]["codec"], self.cipher.seal(payload)))
        for parent in r["parents"]:
            connection.execute("DELETE FROM sync_head WHERE kind=? AND object_id=? AND revision_id=?", (r["kind"], r["object_id"], parent))
        connection.execute("INSERT OR IGNORE INTO sync_head VALUES (?,?,?)", (r["kind"], r["object_id"], rid))
        connection.execute("UPDATE sync_identity SET next_seq=next_seq+1 WHERE singleton=1")

    def published_range(self, actor: str, partition: str, first: int, last: int, *, limit: int = 128) -> list[dict]:
        if first < 1 or first > last or last > MAX_SAFE_INTEGER or not 1 <= limit <= 128:
            raise SyncStorageError("sync_range_invalid")
        if self.db.fetchone("SELECT 1 FROM sync_redaction WHERE actor_id=? AND partition=? AND seq BETWEEN ? AND ? LIMIT 1", (actor,partition,first,last)):
            raise SyncStorageError("sync_range_requires_redaction_protocol")
        if self.db.fetchone("""SELECT 1 FROM sync_journal j JOIN sync_group g ON g.group_id=j.group_id
            WHERE j.actor_id=? AND j.partition=? AND j.seq BETWEEN ? AND ? AND length(g.plan_cipher)=0 LIMIT 1""",(actor,partition,first,last)):
            raise SyncStorageError("sync_group_requires_redaction_protocol")
        return [parse(self.cipher.open(r[0])) for r in self.db.fetchall("""SELECT change_cipher FROM sync_journal
            WHERE actor_id=? AND partition=? AND seq BETWEEN ? AND ? AND published=1
            ORDER BY seq LIMIT ?""", (actor, partition, first, last, limit))]
