"""Device-local, owner-scoped execution storage for the original harness core.

The existing workspace kernel lock owns the database lifetime. SQLite FULL
transactions are the durability barrier; per-session epochs reject stale handles.
Only host-approved replayable bodies may enter this journal. It is not authority
to resume a model request or execute a domain command.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from typing import Callable
from uuid import uuid4

from .content_resources import ensure_capacity
from .learning_production import utc_timestamp
from .purge_storage import directory


class HarnessJournalError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def canonical(value):
    try:
        result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError) as error:
        raise HarnessJournalError("invalid_payload") from error
    ensure_capacity(len(result.encode("utf-8")))
    return result


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _summary(state):
    from .harness_usage import FIELDS
    result = {key: state[key] for key in ('steps', 'tool_executions', 'retry_credits')
              if type(state.get(key)) is int and state[key] >= 0}
    if isinstance(state.get('result_window'), dict):
        window = state['result_window']
        result['result_window'] = {key:window[key] for key in ('projected_requests','content_bytes_saved')
                                   if type(window.get(key)) is int and window[key] >= 0}
    if isinstance(state.get('usage'), list):
        result['usage'] = [None if item is None else {
            key: value for key, value in item.items() if key in FIELDS and type(value) is int and value >= 0}
            for item in state['usage'] if item is None or isinstance(item, dict)]
    return result


def discard_imported_execution(connection):
    """First-import copies carry learning facts, never another device's executor."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_harness_run'").fetchone():
        for table in ('learning_harness_effect', 'learning_harness_event', 'learning_harness_run'):
            connection.execute(f'DELETE FROM {table}')
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_discussion_turn'").fetchone():
        connection.execute("""UPDATE learning_discussion_turn
            SET provider_snapshot_json=json_remove(provider_snapshot_json,'$.executor','$.attempt_id',
                '$.preparation','$.source_digest','$.current_state_revision')
            WHERE json_type(provider_snapshot_json,'$.executor') IS NOT NULL
               OR json_type(provider_snapshot_json,'$.attempt_id') IS NOT NULL
               OR json_type(provider_snapshot_json,'$.preparation') IS NOT NULL
               OR json_type(provider_snapshot_json,'$.source_digest') IS NOT NULL
               OR json_type(provider_snapshot_json,'$.current_state_revision') IS NOT NULL""")


def rejected_output(error_kind, *, coach):
    return (error_kind or '').startswith(('artifact_', 'journal_artifact_')) or (coach and error_kind == 'empty_response')


def erase_sources(connection, owner, sources, *, replay_only=False):
    """Called inside the existing authorized erasure transaction, including backups."""
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='learning_harness_run'").fetchone():
        return []
    targets = {(kind, identifier) for kind, identifier in sources}
    erased = []
    for row in connection.execute(
            "SELECT id,scope_kind,scope_id,source_refs_json,state,json_extract(host_state_json,'$.retired') FROM learning_harness_run WHERE owner_id=? AND state<>'purged'", (owner,)):
        if replay_only and (row[4] == 'canceled' or (row[4] == 'succeeded' and row[5])):
            continue
        refs = {(item["kind"], item["id"]) for item in json.loads(row[3])}
        refs.add((row[1], row[2]))
        if refs.isdisjoint(targets):
            continue
        identifier = row[0]
        connection.execute("DELETE FROM learning_harness_event WHERE owner_id=? AND run_id=?", (owner, identifier))
        connection.execute("DELETE FROM learning_harness_effect WHERE owner_id=? AND run_id=?", (owner, identifier))
        connection.execute("""UPDATE learning_harness_run SET state='purged',header_json=NULL,
            host_state_json='{}',source_refs_json='[]',configuration_hash='',core_event_count=0,model_event_count=0,
            writer_host=NULL,writer_token=NULL,epoch=epoch+1,updated_at=? WHERE owner_id=? AND id=?""",
                           (utc_timestamp(), owner, identifier))
        erased.append(identifier)
    return erased


class HarnessJournal:
    def __init__(self, database, gate, *, owner: str, run_id: str,
                 check: Callable[[], None], bodies_authorized: bool, references=None):
        if bodies_authorized is not True:
            raise HarnessJournalError("body_persistence_not_authorized")
        if not owner or not run_id:
            raise HarnessJournalError("invalid_identity")
        self.db, self.gate, self.owner, self.run_id = database, gate, owner, run_id
        self.check_scope = check
        self.references = references
        self.handles = {}
        self.epoch = None
        self.created = False
        # Reuse the application's existing crash-released, non-expiring lock.
        # A different live host cannot attach to this database to steal a writer.
        gate.add_path(directory(database.database_path) / "sync-v3-writer.lock")
        with gate.access():
            if database._lock is not gate.lock:
                raise HarnessJournalError("workspace_gate_required")
            self.check_scope()
            if not hasattr(gate, "harness_host_id"):
                gate.harness_host_id = str(uuid4())
            self.host_id = gate.harness_host_id
            # This is observation/recovery metadata only: never launch work here.
            with self.transaction() as connection:
                connection.execute("""UPDATE learning_harness_run
                    SET state=CASE WHEN state IN ('queued','running') THEN 'interrupted' ELSE state END,
                        writer_host=NULL,writer_token=NULL,epoch=epoch+1,updated_at=?
                    WHERE owner_id=? AND id=? AND writer_host IS NOT NULL AND writer_host<>?""",
                                   (utc_timestamp(), owner, run_id, self.host_id))

    @contextmanager
    def transaction(self):
        # The normal application connection uses NORMAL. Upgrade only this
        # journal/effect transaction while its existing workspace gate is held.
        with self.gate.access(), self.db._lock:
            connection = self.db.connection
            if connection.in_transaction:
                raise HarnessJournalError("transaction_already_open")
            previous = connection.execute("PRAGMA synchronous").fetchone()[0]
            connection.execute("PRAGMA synchronous=FULL")
            try:
                with self.db.transaction(immediate=True) as transaction:
                    yield transaction
            finally:
                connection.execute(f"PRAGMA synchronous={previous}")

    @contextmanager
    def access(self):
        with self.gate.access():
            self.check_scope()
            yield

    def _row(self, connection=None):
        row = (connection or self.db.connection).execute(
            "SELECT * FROM learning_harness_run WHERE owner_id=? AND id=?", (self.owner, self.run_id)).fetchone()
        if row is None:
            raise HarnessJournalError("not_found")
        if row["state"] == "purged":
            raise HarnessJournalError("content_purged")
        return row

    def _encode(self, value):
        return self.references.encode(value) if self.references is not None else value

    def _decode(self, value):
        if self.references is not None:
            return self.references.decode(value)
        if isinstance(value, dict) and value.get('format') == 'nautilus-harness-references/1':
            raise HarnessJournalError('reference_resolver_required')
        return value

    def _include_references(self, connection):
        if self.references is None:
            return
        row = self._row(connection)
        existing = {(item['kind'], item['id']) for item in json.loads(row['source_refs_json'])}
        combined = existing | {(item['kind'], item['id']) for item in self.references.sources}
        if combined != existing:
            connection.execute('UPDATE learning_harness_run SET source_refs_json=? WHERE owner_id=? AND id=?',
                (canonical([{'kind': kind, 'id': identifier} for kind, identifier in sorted(combined)]), self.owner, self.run_id))

    def begin(self, *, scope_kind, scope_id, configuration, sources, host_state):
        refs = [{"kind": scope_kind, "id": scope_id}, *sources,
                *(self.references.sources if self.references else [])]
        if any(set(ref) != {"kind", "id"} or not all(isinstance(ref[k], str) and ref[k] for k in ref) for ref in refs):
            raise HarnessJournalError("invalid_source_references")
        stored = self._encode(host_state)
        encoded = canonical({"version": 1, "state": stored, "sha256": digest(stored), 'summary': _summary(host_state)})
        with self.access(), self.transaction() as connection:
            if connection.execute("SELECT 1 FROM learning_harness_run WHERE owner_id=? AND id=?", (self.owner, self.run_id)).fetchone():
                raise HarnessJournalError("already_exists")
            now = utc_timestamp()
            connection.execute("""INSERT INTO learning_harness_run
                (owner_id,id,scope_kind,scope_id,configuration_hash,source_refs_json,host_state_json,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)""", (self.owner, self.run_id, scope_kind, scope_id,
                    digest(configuration), canonical(refs), encoded, now, now))
        self.created = True

    def inspect(self, *, configuration=None):
        with self.access():
            row = self._row()
            if configuration is not None and row["configuration_hash"] != digest(configuration):
                raise HarnessJournalError("configuration_changed")
            checkpoint = json.loads(row["host_state_json"])
            if checkpoint.get("version") != 1 or checkpoint.get("sha256") != digest(checkpoint.get("state")):
                raise HarnessJournalError("host_checkpoint_corrupted")
            return {"state": row["state"], "epoch": row["epoch"],
                    "host_state": ({'version': 1, 'retired': True, 'summary': checkpoint.get('summary', {})}
                                   if checkpoint.get('retired') else self._decode(checkpoint["state"])),
                    "core_event_count": row["core_event_count"],
                    "model_event_count": row["model_event_count"]}

    def assert_live(self, *, require_writer=True):
        with self.access():
            row = self.db.fetchone("""SELECT state,epoch,writer_host,writer_token
                FROM learning_harness_run WHERE owner_id=? AND id=?""", (self.owner, self.run_id))
            if row is None or row[0] != 'running' or self.epoch is None or row[1] != self.epoch:
                raise HarnessJournalError('run_not_active')
            if require_writer and (row[2] != self.host_id or row[3] not in self.handles):
                raise HarnessJournalError('ownership_lost')

    def _check_id(self, identifier):
        if identifier != self.run_id:
            raise HarnessJournalError("not_found")

    def _claim(self, connection, row):
        if row["writer_token"] is not None:
            raise HarnessJournalError("already_owned")
        if row["state"] in {"succeeded", "canceled"}:
            raise HarnessJournalError("not_resumable")
        token = str(uuid4())
        epoch = row["epoch"] + 1
        connection.execute("""UPDATE learning_harness_run SET writer_host=?,writer_token=?,epoch=?,
            state='running',updated_at=? WHERE owner_id=? AND id=?""",
                           (self.host_id, token, epoch, utc_timestamp(), self.owner, self.run_id))
        return token, epoch

    def create(self, header, inherited_event_count=0):
        if not isinstance(header, dict):
            raise HarnessJournalError("invalid_header")
        self._check_id(header.get("id"))
        if type(inherited_event_count) is not int or inherited_event_count < 0:
            raise HarnessJournalError("invalid_inherited_count")
        with self.access(), self.transaction() as connection:
            row = self._row(connection)
            if row["header_json"] is not None:
                raise HarnessJournalError("already_exists")
            token, epoch = self._claim(connection, row)
            connection.execute("""UPDATE learning_harness_run SET header_json=?,inherited_event_count=?
                WHERE owner_id=? AND id=?""", (canonical(header), inherited_event_count, self.owner, self.run_id))
        self.epoch = epoch
        self.handles[token] = {"access": "write", "epoch": epoch, "seen": row["core_event_count"]}
        return self._metadata(token)

    def open(self, identifier, access):
        self._check_id(identifier)
        if access not in {"read", "write"}:
            raise HarnessJournalError("invalid_access")
        with self.access(), self.transaction() as connection:
            row = self._row(connection)
            if row["header_json"] is None:
                raise HarnessJournalError("not_found")
            if access == "write":
                token, epoch = self._claim(connection, row)
            else:
                token, epoch = str(uuid4()), None
        self.handles[token] = {"access": access, "epoch": epoch, "seen": row["core_event_count"]}
        if access == "write":
            self.epoch = epoch
        return self._metadata(token)

    def _metadata(self, token):
        with self.access():
            row = self._row()
            return {"token": token, "header": json.loads(row["header_json"]),
                    "access": self.handles[token]["access"], "inheritedEventCount": row["inherited_event_count"],
                    "eventCount": row["core_event_count"]}

    def _handle(self, token, *, write=False, connection=None):
        handle = self.handles.get(token)
        if handle is None:
            raise HarnessJournalError("handle_closed")
        row = self._row(connection)
        if write and handle["access"] != "write":
            raise HarnessJournalError("read_only")
        if write and row['state'] != 'running':
            raise HarnessJournalError('run_not_active')
        if handle["access"] == "write" and (row["writer_token"] != token or row["epoch"] != handle["epoch"]):
            raise HarnessJournalError("ownership_lost")
        if row["core_event_count"] < handle["seen"]:
            raise HarnessJournalError("history_rewound")
        handle["seen"] = row["core_event_count"]
        return row

    def _writer(self, connection=None):
        token = next((key for key, handle in self.handles.items() if handle["access"] == "write"), None)
        if token is None:
            raise HarnessJournalError("writer_required")
        return self._handle(token, write=True, connection=connection)

    def read(self, token, offset=0, length=None):
        if type(offset) is not int or offset < 0 or (length is not None and (type(length) is not int or length < 0)):
            raise HarnessJournalError("invalid_slice")
        with self.access():
            row = self._handle(token)
            stop = row["core_event_count"] if length is None else min(row["core_event_count"], offset + length)
            records = self.db.fetchall("""SELECT seq,payload_json,sha256 FROM learning_harness_event
                WHERE owner_id=? AND run_id=? AND stream='core' AND seq>=? AND seq<? ORDER BY seq""",
                                      (self.owner, self.run_id, offset, stop))
            if len(records) != max(0, stop - offset):
                raise HarnessJournalError("history_incomplete")
            events = []
            for seq, payload, expected in records:
                if hashlib.sha256(payload.encode()).hexdigest() != expected:
                    raise HarnessJournalError("history_corrupted")
                event = self._decode(json.loads(payload))
                if event.get("seq") != seq:
                    raise HarnessJournalError("history_corrupted")
                events.append(event)
            return events

    def append(self, token, events):
        encoded = [(event, canonical(self._encode(event))) for event in events]
        with self.access(), self.transaction() as connection:
            row = self._handle(token, write=True, connection=connection)
            self._include_references(connection)
            start = row["core_event_count"]
            for index, (event, payload) in enumerate(encoded):
                if type(event.get("seq")) is not int or event["seq"] != start + index:
                    raise HarnessJournalError("cursor_mismatch")
                connection.execute("INSERT INTO learning_harness_event VALUES (?,?,?,?,?,?)",
                                   (self.owner, self.run_id, "core", start + index, payload,
                                    hashlib.sha256(payload.encode()).hexdigest()))
            connection.execute("""UPDATE learning_harness_run SET core_event_count=?,updated_at=?
                WHERE owner_id=? AND id=?""", (start + len(events), utc_timestamp(), self.owner, self.run_id))
        self.handles[token]["seen"] = start + len(events)

    def flush(self, token):
        # append/checkpoint already ACK only after SQLite synchronous=FULL commit.
        with self.access():
            self._handle(token, write=True)

    def close_handle(self, token):
        handle = self.handles.pop(token, None)
        if handle is None:
            return
        if handle["access"] == "write":
            with self.gate.access(), self.transaction() as connection:
                connection.execute("""UPDATE learning_harness_run SET writer_host=NULL,writer_token=NULL
                    WHERE owner_id=? AND id=? AND writer_token=? AND epoch=?""",
                                   (self.owner, self.run_id, token, handle["epoch"]))

    def stat(self, identifier):
        if identifier != self.run_id:
            return None
        with self.access():
            row = self.db.fetchone("SELECT * FROM learning_harness_run WHERE owner_id=? AND id=?",
                                   (self.owner, self.run_id))
            if row is None or row["state"] == "purged" or row["header_json"] is None:
                return None
            return {"header": json.loads(row["header_json"]), "eventCount": row["core_event_count"],
                    "revision": str(row["core_event_count"])}

    def checkpoint(self, state, *, clear_partial=False):
        stored = self._encode(state)
        payload = canonical({"version": 1, "state": stored, "sha256": digest(stored), 'summary': _summary(state)})
        with self.access(), self.transaction() as connection:
            self._writer(connection)
            self._include_references(connection)
            connection.execute("UPDATE learning_harness_run SET host_state_json=?,updated_at=? WHERE owner_id=? AND id=?",
                               (payload, utc_timestamp(), self.owner, self.run_id))
            if clear_partial:
                connection.execute("DELETE FROM learning_harness_event WHERE owner_id=? AND run_id=? AND stream='model'",
                                   (self.owner, self.run_id))
                connection.execute("UPDATE learning_harness_run SET model_event_count=0 WHERE owner_id=? AND id=?",
                                   (self.owner, self.run_id))

    def append_partial(self, chunks):
        with self.access(), self.transaction() as connection:
            row = self._writer(connection)
            self._include_references(connection)
            start = row["model_event_count"]
            for index, chunk in enumerate(chunks):
                payload = canonical(self._encode(chunk))
                connection.execute("INSERT INTO learning_harness_event VALUES (?,?,?,?,?,?)",
                                   (self.owner, self.run_id, "model", start + index, payload,
                                    hashlib.sha256(payload.encode()).hexdigest()))
            connection.execute("UPDATE learning_harness_run SET model_event_count=? WHERE owner_id=? AND id=?",
                               (start + len(chunks), self.owner, self.run_id))

    def prepare_effect(self, key, name, args):
        fingerprint = digest(args)
        with self.access(), self.transaction() as connection:
            self._writer(connection)
            old = connection.execute("""SELECT tool_name,arguments_hash,state,result_json FROM learning_harness_effect
                WHERE owner_id=? AND run_id=? AND operation_key=?""", (self.owner, self.run_id, key)).fetchone()
            if old:
                if old[0] != name or old[1] != fingerprint:
                    raise HarnessJournalError("effect_conflict")
                return {"state": old[2], "result": self._decode(json.loads(old[3])) if old[3] is not None else None}
            now = utc_timestamp()
            connection.execute("INSERT INTO learning_harness_effect VALUES (?,?,?,?,?,'started',NULL,?,?)",
                               (self.owner, self.run_id, key, name, fingerprint, now, now))
            return {"state": "new", "result": None}

    def applied_effect(self, key, name, args):
        """Look up a matching committed outcome without claiming a writer or replaying work."""
        with self.access():
            row = self.db.fetchone("""SELECT tool_name,arguments_hash,state,result_json
                FROM learning_harness_effect WHERE owner_id=? AND run_id=? AND operation_key=?""",
                (self.owner,self.run_id,key))
            if row is None:
                return None
            if row['tool_name'] != name or row['arguments_hash'] != digest(args):
                raise HarnessJournalError('effect_conflict')
            return self._decode(json.loads(row['result_json'])) if row['state'] == 'applied' else None

    def apply_transactional(self, key, name, args, apply):
        """Domain write and receipt share this transaction; caller does no external I/O."""
        old = self.prepare_effect(key, name, args)
        if old["state"] == "applied":
            return old["result"]
        if old["state"] == "unknown":
            raise HarnessJournalError("effect_outcome_unknown")
        with self.access(), self.transaction() as connection:
            self._writer(connection)
            current = connection.execute("""SELECT state,result_json FROM learning_harness_effect
                WHERE owner_id=? AND run_id=? AND operation_key=?""", (self.owner, self.run_id, key)).fetchone()
            if current["state"] == "applied":
                return self._decode(json.loads(current["result_json"]))
            result = apply(connection, args, key)
            encoded = canonical(self._encode(result))
            self._include_references(connection)
            connection.execute("""UPDATE learning_harness_effect SET state='applied',result_json=?,updated_at=?
                WHERE owner_id=? AND run_id=? AND operation_key=?""",
                               (encoded, utc_timestamp(), self.owner, self.run_id, key))
        return result

    def record_effect(self, key, result, *, unknown=False):
        with self.access(), self.transaction() as connection:
            self._writer(connection)
            self._include_references(connection)
            cursor = connection.execute("""UPDATE learning_harness_effect SET state=?,result_json=?,updated_at=?
                WHERE owner_id=? AND run_id=? AND operation_key=? AND state<>'applied'""",
                                        ("unknown" if unknown else "applied", None if unknown else canonical(self._encode(result)),
                                         utc_timestamp(), self.owner, self.run_id, key))
            if cursor.rowcount != 1:
                raise HarnessJournalError("effect_state_conflict")

    def effects(self, *, results_for=None):
        with self.access():
            self._row()
            results = [dict(row) for row in self.db.fetchall("""SELECT operation_key,tool_name,arguments_hash,state,
                    CASE WHEN ? IS NULL OR tool_name=? THEN result_json END AS result_json
                FROM learning_harness_effect WHERE owner_id=? AND run_id=? ORDER BY operation_key""",
                    (results_for, results_for, self.owner, self.run_id))]
            for row in results:
                if row['result_json'] is not None:
                    row['result_json'] = canonical(self._decode(json.loads(row['result_json'])))
            return results

    def mark_result(self, state):
        if state not in {"succeeded", "failed", "canceled", "interrupted"}:
            raise HarnessJournalError("invalid_terminal_state")
        with self.gate.access(), self.transaction() as connection:
            if self.epoch is None and self.created:
                connection.execute("""UPDATE learning_harness_run SET state=?,updated_at=?
                    WHERE owner_id=? AND id=? AND epoch=0 AND state='queued' AND writer_token IS NULL""",
                                   (state, utc_timestamp(), self.owner, self.run_id))
                return
            connection.execute("""UPDATE learning_harness_run SET state=?,updated_at=?
                WHERE owner_id=? AND id=? AND epoch=? AND state='running'""",
                               (state, utc_timestamp(), self.owner, self.run_id, self.epoch))

    def reject_publication(self, *, canceled=False):
        """Keep the trace and apply the domain's terminal decision after the writer exits."""
        with self.gate.access(), self.transaction() as connection:
            connection.execute("""UPDATE learning_harness_run SET state=?,updated_at=?
                WHERE owner_id=? AND id=? AND writer_token IS NULL AND (state='succeeded'
                OR (? AND state IN ('queued','failed','interrupted')))""",
                ('canceled' if canceled else 'failed', utc_timestamp(), self.owner, self.run_id, canceled))

    def retire_content(self):
        """After the application commits its answer, keep only execution metadata.

        The caller must first prove the authoritative answer was saved. This
        operation never executes a tool or removes a domain fact/answer version.
        """
        with self.gate.access(), self.transaction() as connection:
            row = self._row(connection)
            if row['state'] != 'succeeded' or row['writer_token'] is not None:
                return False
            if connection.execute("SELECT 1 FROM learning_harness_effect WHERE owner_id=? AND run_id=? AND state<>'applied'",
                                  (self.owner, self.run_id)).fetchone():
                return False
            checkpoint = json.loads(row['host_state_json'])
            if checkpoint.get('retired'):
                return True
            metadata = canonical({'version': 1, 'retired': True, 'state': None,
                                  'sha256': digest(None), 'summary': checkpoint.get('summary', {})})
            connection.execute('DELETE FROM learning_harness_event WHERE owner_id=? AND run_id=?', (self.owner, self.run_id))
            connection.execute('UPDATE learning_harness_effect SET result_json=NULL WHERE owner_id=? AND run_id=?',
                               (self.owner, self.run_id))
            connection.execute('''UPDATE learning_harness_run SET header_json=NULL,host_state_json=?,
                core_event_count=0,model_event_count=0,updated_at=? WHERE owner_id=? AND id=?''',
                               (metadata, utc_timestamp(), self.owner, self.run_id))
            return True

    def rpc(self, operation, params):
        if operation == "create":
            return self.create(params["header"], params.get("inheritedEventCount", 0))
        if operation == "open":
            return self.open(params["id"], params["access"])
        if operation == "read":
            return self.read(params["token"], params.get("offset", 0), params.get("length"))
        if operation == "append":
            return self.append(params["token"], params["events"])
        if operation == "flush":
            return self.flush(params["token"])
        if operation == "close":
            return self.close_handle(params["token"])
        if operation == "stat":
            return self.stat(params["id"])
        if operation == "list":
            item = self.stat(self.run_id)
            return [item] if item is not None else []
        raise HarnessJournalError("unknown_storage_operation")

    def close(self):
        for token in list(self.handles):
            self.close_handle(token)
