"""Encrypted local SQL deltas for recoverable source-side dual-store writes.

These plans are trusted local recovery input, never a wire format or a remote
projection. Business code runs once, in rollback-only preparation transactions.
"""
from __future__ import annotations

import base64
import hashlib
import math
import re
import threading
from contextlib import contextmanager, ExitStack
from uuid import uuid4

from .sync_canonical import encode, parse
from .sync_registry import validate_schema_coverage
from .sync_storage import SyncStorageError, _hash


COORDINATORS = {"sync_local_group", "sync_local_apply_marker", "sync_settings_file_plan"}


def _fail(reason):
    raise SyncStorageError("sync_source_" + reason)


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _pack(value):
    if value is None:
        return ["null"]
    if type(value) is bytes:
        return ["blob", base64.b64encode(value).decode("ascii")]
    if type(value) is str:
        return ["text", value]
    if type(value) is int:
        return ["integer", str(value)]
    if type(value) is float and math.isfinite(value):
        return ["real", value.hex()]
    _fail("value_type")


def _unpack(value):
    try:
        tag = value[0]
        if value == ["null"]:
            return None
        if type(value) is not list or len(value) != 2 or type(value[1]) is not str:
            _fail("value_type")
        if tag == "text":
            result = value[1]
        elif tag == "blob":
            result = base64.b64decode(value[1], validate=True)
        elif tag == "integer":
            result = int(value[1])
        elif tag == "real":
            result = float.fromhex(value[1])
        else:
            _fail("value_type")
        if _pack(result) != value:
            _fail("value_type")
        return result
    except (ValueError, TypeError, IndexError):
        _fail("value_type")


def _row_values(row):
    return [_pack(value) for value in row]


class SourceUnits:
    def __init__(self, runtime):
        self.runtime = runtime
        self.databases = runtime.databases
        self.gate = runtime.gate
        self.cipher = runtime.stores["main"].cipher
        self.local = threading.local()
        self.tables = {}
        self.schemas = {}
        self.fault = lambda boundary: runtime.fault(boundary)

    @property
    def active(self):
        return bool(getattr(self.local, "active", False))

    @property
    def recording(self):
        return self.active and bool(getattr(self.local, "recording", False))

    def _schema(self, connection):
        rows = [list(row) for row in connection.execute(
            "SELECT type,name,tbl_name,sql FROM main.sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )]
        return hashlib.sha256(encode(rows)).hexdigest()

    def install(self):
        with self.runtime.internal():
            for partition, db in self.databases.items():
                c = db.connection
                validate_schema_coverage(c, partition, with_sync_metadata=True)
                self.schemas[partition] = self._schema(c)
                tables = {}
                for row in c.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
                    table = row[0]
                    if table in COORDINATORS:
                        continue
                    fields = list(c.execute("PRAGMA main.table_xinfo(" + _quote(table) + ")"))
                    if any(field[6] for field in fields):
                        _fail("unsupported_schema")
                    columns = [field[1] for field in fields]
                    primary = [field[1] for field in sorted(fields, key=lambda field: field[5]) if field[5]]
                    if not primary:
                        _fail("primary_key_required")
                    automatic = primary[0] if len(primary) == 1 and next(field[2] for field in fields if field[1] == primary[0]).upper() == "INTEGER" else None
                    unique = []
                    for index in c.execute("PRAGMA main.index_list(" + _quote(table) + ")"):
                        if not index[2]:
                            continue
                        keys = [(field[2], field[4]) for field in c.execute("PRAGMA main.index_xinfo(" + _quote(index[1]) + ")") if field[5]]
                        if any(key is None for key, _ in keys):
                            _fail("unsupported_unique_index")
                        definition = c.execute("SELECT sql FROM main.sqlite_master WHERE type='index' AND name=?", (index[1],)).fetchone()
                        predicate = re.split(r"\bWHERE\b", definition[0], maxsplit=1, flags=re.I)[1] if index[4] else None
                        unique.append((keys, predicate))
                    unique.append(([(key, "BINARY") for key in primary], None))
                    tables[table] = dict(columns=columns, primary=primary, automatic=automatic, unique=unique)
                self.tables[partition] = tables
                c.execute("CREATE TEMP TABLE sync_source_event(event_id INTEGER PRIMARY KEY)")
                c.create_function("sync_source_recording", 0, lambda: int(self.recording))
                c.create_function("sync_source_before_insert", -1, lambda table, *values, p=partition: self._before_insert(p, table, values))
                c.create_function("sync_source_after_insert", -1, lambda table, *values, p=partition: self._after_insert(p, table, values))
                c.create_function("sync_source_update", -1, lambda table, *values, p=partition: self._update(p, table, values))
                c.create_function("sync_source_delete", -1, lambda table, *values, p=partition: self._record(p, table, "delete", [list(values)], None))
                for table, info in tables.items():
                    literal = "'" + table.replace("'", "''") + "'"
                    new = ",".join("NEW." + _quote(column) for column in info["columns"])
                    old = ",".join("OLD." + _quote(column) for column in info["columns"])
                    for suffix, action, body in (
                        ("bi", "BEFORE INSERT", f"SELECT sync_source_before_insert({literal},{new});"),
                        ("ai", "AFTER INSERT", f"INSERT INTO sync_source_event VALUES(sync_source_after_insert({literal},{new}));"),
                        ("au", "AFTER UPDATE", f"INSERT INTO sync_source_event VALUES(sync_source_update({literal},{old},{new}));"),
                        ("ad", "AFTER DELETE", f"INSERT INTO sync_source_event VALUES(sync_source_delete({literal},{old}));"),
                    ):
                        c.execute(f"CREATE TEMP TRIGGER {_quote('sync_source_'+table+'_'+suffix)} {action} ON main.{_quote(table)} WHEN sync_source_recording() BEGIN {body} END")

    def close(self):
        with self.runtime.internal():
            if self.active:
                _fail("operation_active")
            for db in self.databases.values():
                c = db.connection
                for row in c.execute("SELECT name FROM sqlite_temp_master WHERE type='trigger' AND name LIKE 'sync_source_%'").fetchall():
                    c.execute("DROP TRIGGER " + _quote(row[0]))
                c.execute("DROP TABLE IF EXISTS temp.sync_source_event")

    def _conflicts(self, partition, table, values):
        info = self.tables[partition][table]
        c = self.databases[partition].connection
        incoming = dict(zip(info["columns"], values))
        found = {}
        for keys, predicate in info["unique"]:
            if any(incoming[key] is None for key, _ in keys):
                continue
            if predicate:
                columns = ",".join(map(_quote, info["columns"]))
                if not c.execute(f"WITH incoming({columns}) AS (VALUES ({','.join('?' for _ in values)})) SELECT 1 FROM incoming WHERE {predicate}", tuple(values)).fetchone():
                    continue
            condition = " AND ".join(_quote(key) + " COLLATE " + _quote(collation) + " IS ?" for key, collation in keys)
            if predicate:
                condition += " AND (" + predicate + ")"
            columns = ",".join(map(_quote, info["columns"]))
            for row in c.execute(f"SELECT {columns} FROM {_quote(table)} WHERE {condition}", tuple(incoming[key] for key, _ in keys)):
                packed = _row_values(row)
                found[encode(packed)] = list(row)
        return list(found.values())

    def _insert_key(self, partition, table, values):
        info = self.tables[partition][table]
        return encode([_pack(value) for column, value in zip(info["columns"], values) if column != info["automatic"]])

    def _before_insert(self, partition, table, values):
        key = self._insert_key(partition, table, values)
        self.local.pending[(partition, table, key)] = (self.local.counter, self._conflicts(partition, table, values))
        return 1

    def _after_insert(self, partition, table, values):
        key = self._insert_key(partition, table, values)
        checkpoint, old = self.local.pending.pop((partition, table, key))
        # recursive_triggers may have already recorded REPLACE's implicit DELETE.
        deleted = {encode(event["old"][0]) for identifier, event in self.local.events.items()
                   if identifier > checkpoint and event["partition"] == partition and event["table"] == table and event["op"] == "delete"}
        old = [row for row in old if encode(_row_values(row)) not in deleted]
        return self._record(partition, table, "insert", old, list(values))

    def _update(self, partition, table, values):
        size = len(self.tables[partition][table]["columns"])
        return self._record(partition, table, "update", [list(values[:size])], list(values[size:]))

    def _record(self, partition, table, operation, old, new):
        self.local.counter += 1
        self.local.events[self.local.counter] = dict(partition=partition, table=table, op=operation,
            columns=self.tables[partition][table]["columns"], old=[_row_values(row) for row in old],
            new=_row_values(new) if new is not None else None)
        return self.local.counter

    @contextmanager
    def transaction(self, partition):
        if not self.active:
            _fail("operation_required")
        c = self.databases[partition].connection
        checkpoint = self.local.counter
        self.local.savepoint += 1
        name = "sync_source_savepoint_" + str(self.local.savepoint)
        c.execute("SAVEPOINT " + name)
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK TO " + name)
            c.execute("RELEASE " + name)
            self.local.events = {identifier: event for identifier, event in self.local.events.items()
                                 if identifier <= checkpoint or event["partition"] != partition}
            self.local.pending = {key: value for key, value in self.local.pending.items() if key[0] != partition}
            raise
        else:
            c.execute("RELEASE " + name)

    @contextmanager
    def operation(self, *, before_capture=None):
        if self.runtime.internal_active:
            if before_capture is not None:_fail('purge_operation_nested')
            yield
            return
        with self.gate.access():
            if self.active:
                if before_capture is not None:_fail('purge_operation_nested')
                yield
                return
            self.local.active = self.local.recording = True
            self.local.events, self.local.pending = {}, {}
            self.local.counter = self.local.savepoint = 0
            begun = []
            group = str(uuid4())
            internal = ExitStack()
            try:
                for partition, db in self.databases.items():
                    if self._schema(db.connection) != self.schemas[partition] or db.connection.in_transaction:
                        _fail("schema_or_transaction_changed")
                    db.connection.execute("BEGIN IMMEDIATE")
                    begun.append(db)
                    db.sync_capture.after_begin()
                yield
                if before_capture is not None:
                    # Validation and business work have run once. The durable
                    # fence may now close public access; keep preparation and
                    # its rollback inside the same internal read barrier.
                    internal.enter_context(self.runtime.internal())
                    before_capture()
                self.runtime.capture_work_unit(group)
                valid = {partition: {row[0] for row in db.connection.execute("SELECT event_id FROM temp.sync_source_event")}
                         for partition, db in self.databases.items()}
                entries = [event for identifier, event in sorted(self.local.events.items()) if identifier in valid[event["partition"]]]
                plan = dict(version=1, group_id=group, schemas=dict(self.schemas), entries=entries)
            finally:
                self.local.recording = False
                failure = None
                try:
                    for db in reversed(begun):
                        try:
                            try:
                                db.connection.rollback()
                            finally:
                                db.sync_capture.after_end()
                        except BaseException as error:
                            self.gate.ready = False
                            failure = error
                finally:
                    self.local.active = False
                    self.local.events, self.local.pending = {}, {}
                    internal.close()
                if failure is not None:
                    raise failure
            if not entries:
                return
            digest = _hash(b"nautilus/source-unit/3\0", plan)
            self.gate.ready = False
            with self.runtime.internal():
                try:
                    with self.databases["main"].transaction(immediate=True) as c:
                        c.execute("INSERT INTO sync_local_group VALUES (?,?,?,'planned')", (group, digest, self.cipher.seal(encode(plan))))
                    self.fault("source_plan_committed")
                    self._apply(plan, digest)
                except BaseException:
                    self.gate.ready = False
                    raise
            self.gate.ready = before_capture is None
            notify=getattr(self.runtime,'notify_commit',None)
            if notify:notify()

    def _validate_plan(self, plan, digest):
        if set(plan) != {"version", "group_id", "schemas", "entries"} or plan["version"] != 1 or _hash(b"nautilus/source-unit/3\0", plan) != digest:
            _fail("plan_invalid")
        if plan["schemas"] != self.schemas:
            _fail("schema_changed")
        for partition, db in self.databases.items():
            if self._schema(db.connection) != plan["schemas"][partition]:
                _fail("schema_changed")
        for event in plan["entries"]:
            if set(event) != {"partition", "table", "op", "columns", "old", "new"}:
                _fail("delta_invalid")
            info = self.tables.get(event["partition"], {}).get(event["table"])
            if info is None or event["columns"] != info["columns"] or event["op"] not in {"insert", "update", "delete"}:
                _fail("delta_invalid")
            rows = [*event["old"], *([event["new"]] if event["new"] is not None else [])]
            if (event["op"] in {"update", "delete"} and len(event["old"]) != 1
                    or (event["op"] == "delete") != (event["new"] is None)):
                _fail("delta_invalid")
            for row in rows:
                if len(row) != len(info["columns"]):
                    _fail("delta_invalid")
                values = list(map(_unpack, row))
                if any(values[info["columns"].index(key)] is None for key in info["primary"]):
                    _fail("primary_key_required")

    def _find(self, c, table, info, values):
        params = tuple(values[info["columns"].index(key)] for key in info["primary"])
        condition = " AND ".join(_quote(key) + " IS ?" for key in info["primary"])
        row = c.execute(f"SELECT {','.join(map(_quote, info['columns']))} FROM {_quote(table)} WHERE {condition}", params).fetchone()
        return row, condition, params

    def _replay(self, partition, c, event):
        table = event["table"]
        info = self.tables[partition][table]
        old = [list(map(_unpack, row)) for row in event["old"]]
        new = list(map(_unpack, event["new"])) if event["new"] is not None else None
        if event["op"] == "insert":
            conflicts = self._conflicts(partition, table, new)
            if {encode(_row_values(row)) for row in conflicts} != {encode(row) for row in event["old"]}:
                _fail("precondition_changed")
            columns = ",".join(map(_quote, info["columns"]))
            c.execute(f"INSERT OR REPLACE INTO {_quote(table)}({columns}) VALUES ({','.join('?' for _ in new)})", tuple(new))
            return
        row, condition, params = self._find(c, table, info, old[0])
        if row is None or _row_values(row) != event["old"][0]:
            # A preceding FK cascade can already have produced this exact delta.
            current = self._find(c, table, info, new)[0] if new is not None else row
            if (new is None and row is None
                    or current is not None and _row_values(current) == event["new"]
                    and (row is None or _row_values(row) == event["new"])):
                return
            _fail("precondition_changed")
        if event["op"] == "delete":
            c.execute(f"DELETE FROM {_quote(table)} WHERE {condition}", params)
        else:
            changed = [index for index in range(len(new)) if event["old"][0][index] != event["new"][index]]
            if changed:
                assignments = ",".join(_quote(info["columns"][index]) + "=?" for index in changed)
                c.execute(f"UPDATE {_quote(table)} SET {assignments} WHERE {condition}", (*[new[index] for index in changed], *params))

    def _apply(self, plan, digest):
        self._validate_plan(plan, digest)
        group = plan["group_id"]
        learning = self.databases["learning"]
        mirror = learning.fetchone("SELECT plan_digest FROM sync_local_group WHERE group_id=?", (group,))
        if mirror is not None and mirror[0] != digest:
            _fail("group_collision")
        if mirror is None:
            with learning.transaction(immediate=True) as c:
                c.execute("INSERT INTO sync_local_group VALUES (?,?,?,'planned')", (group, digest, b""))
        for partition in ("main", "learning"):
            db = self.databases[partition]
            marker = db.fetchone("SELECT plan_digest FROM sync_local_apply_marker WHERE group_id=?", (group,))
            if marker is not None:
                if marker[0] != digest:
                    _fail("group_collision")
                continue
            with db.transaction(immediate=True) as c:
                c.execute("PRAGMA defer_foreign_keys=ON")
                triggers = list(c.execute("SELECT name,sql FROM main.sqlite_master WHERE type='trigger' ORDER BY name"))
                for trigger in triggers:
                    c.execute("DROP TRIGGER " + _quote(trigger[0]))
                for event in plan["entries"]:
                    if event["partition"] == partition:
                        self._replay(partition, c, event)
                for trigger in triggers:
                    c.execute(trigger[1])
                if c.execute("PRAGMA foreign_key_check").fetchone():
                    _fail("foreign_key_invalid")
                c.execute("INSERT INTO sync_local_apply_marker VALUES (?,?)", (group, digest))
            self.fault("source_partition_" + partition)
        with learning.transaction(immediate=True) as c:
            c.execute("UPDATE sync_local_group SET state='published' WHERE group_id=?", (group,))
        self.fault("source_published_learning")
        with self.databases["main"].transaction(immediate=True) as c:
            c.execute("UPDATE sync_local_group SET state='published',plan_cipher=? WHERE group_id=?", (b"", group))

    def recover(self):
        with self.runtime.internal():
            self.gate.ready = False
            main = self.databases["main"]
            for row in self.databases["learning"].fetchall("SELECT group_id,plan_digest FROM sync_local_group WHERE state='planned'"):
                primary = main.fetchone("SELECT plan_digest,state FROM sync_local_group WHERE group_id=?", (row[0],))
                if primary is None or primary[0] != row[1] or primary[1] != "planned":
                    _fail("plan_missing")
            for row in main.fetchall("SELECT group_id,plan_digest,plan_cipher FROM sync_local_group WHERE state='planned' ORDER BY rowid"):
                plan = parse(self.cipher.open(row[2]))
                if plan["group_id"] != row[0]:
                    _fail("group_collision")
                self._apply(plan, row[1])
            self.gate.ready = True
