"""Opt-in durable remote reception, independent of local-source sequence allocation.

The host supplies current pairing/owner authorization. Network transport and
historical import are deliberately outside this adapter. All entrypoints share
the capture runtime's gate; recovery projects SQL only, never service commands.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from .sync_canonical import MAX_SAFE_INTEGER, encode, normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError, _hash
from . import sync_projection as domains


def fail(reason):
    raise SyncStorageError("sync_receive_" + reason)


def exact(value, keys):
    if type(value) is not dict or set(value) != set(keys.split()):
        fail("fields")


def identifier(value):
    if type(value) is not str or not value:
        fail("identity")


def digest(value):
    if type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value):
        fail("digest")


def descriptor(value):
    exact(value, "sha256 byte_length codec")
    digest(value["sha256"])
    if type(value["byte_length"]) is not int or not 0 <= value["byte_length"] <= MAX_SAFE_INTEGER or value["codec"] not in {"json", "raw"}:
        fail("payload_descriptor")


def position(value):
    exact(value, "stream seq")
    exact(value["stream"], "actor_id partition")
    identifier(value["stream"]["actor_id"])
    if value["stream"]["partition"] not in {"main", "learning"} or type(value["seq"]) is not int or not 1 <= value["seq"] <= MAX_SAFE_INTEGER:
        fail("position")
    return value["stream"]["actor_id"], value["stream"]["partition"], value["seq"]


def adapter(kind):
    if kind in {'learning_stream','standard_package'}:
        from . import sync_learning_stream
        return sync_learning_stream
    if kind=='business_setting':
        from . import sync_settings
        return sync_settings
    if kind == "study_clock_period":
        from . import sync_clock
        return sync_clock
    if kind == 'reminder_preferences':
        from . import sync_reminders
        return sync_reminders
    return domains


def partition_for(kind):
    if kind=='business_setting':
        return 'main'
    return "learning" if kind in {"study_clock_period", "reminder_preferences", "learning_stream", "standard_package"} else domains.KIND_PARTITIONS.get(kind)


class Receiver:
    def __init__(self, runtime, authorize):
        self.runtime, self.authorize = runtime, authorize
        self.stores = runtime.stores
        self.main = self.stores["main"]
        self.db, self.cipher = self.main.db, self.main.cipher
        self.fault = lambda _: None
        self.now = lambda: datetime.now(timezone.utc).isoformat()

    def _owners(self, peer):
        identifier(peer)
        # This callback checks the paired peer in THIS workspace, including
        # revocation. origin_device_id in a payload is never authorization.
        owners = self.authorize(self.runtime.workspace, peer)
        if not isinstance(owners, (set, frozenset)) or not owners or not owners <= set(self.runtime.owner_mapping.values()):
            fail("unauthorized_peer")
        return owners

    def _group(self, group):
        row = self.db.fetchone("SELECT * FROM sync_receive_group WHERE group_id=?", (group,))
        if row is None:
            fail("manifest_required")
        return row, parse(self.cipher.open(row["manifest_cipher"]))

    def _stream(self, actor, partition):
        row = self.stores[partition].db.fetchone("SELECT * FROM sync_cursor WHERE actor_id=? AND partition=?", (actor, partition))
        if row is not None and row["quarantined"]:
            fail("stream_quarantined")
        return row

    def _quarantine(self, actor, partition):
        with self.stores[partition].db.transaction(immediate=True) as c:
            c.execute("INSERT INTO sync_cursor(actor_id,partition,quarantined) VALUES (?,?,1) ON CONFLICT(actor_id,partition) DO UPDATE SET quarantined=1", (actor, partition))
        fail("sequence_collision")

    def receive_manifest(self, peer, manifest, *, max_bytes=256*1024):
        with self.runtime.access(), self.runtime.internal():
            self._owners(peer)
            exact(manifest, "workspace_id group_id members required_payloads")
            identifier(manifest["group_id"])
            if manifest["workspace_id"] != self.runtime.workspace:
                fail("workspace")
            if len(encode(manifest)) > max_bytes or type(manifest["members"]) is not list or not manifest["members"] or type(manifest["required_payloads"]) is not list:
                fail("manifest_limit")
            positions, hashes = set(), set()
            for member in manifest["members"]:
                exact(member, "position revision_id change_digest")
                key = position(member["position"])
                digest(member["revision_id"]); digest(member["change_digest"])
                if key in positions or key[0] == self.runtime.actor:
                    fail("manifest_position")
                positions.add(key)
                self._stream(*key[:2])
            for item in manifest["required_payloads"]:
                descriptor(item)
                if item["sha256"] in hashes:
                    fail("manifest_duplicate_payload")
                hashes.add(item["sha256"])
            value = _hash(b"nautilus/receive-manifest/3\0", manifest)
            row = self.db.fetchone("SELECT manifest_digest FROM sync_receive_group WHERE group_id=?", (manifest["group_id"],))
            if row:
                if row[0] != value:
                    fail("manifest_collision")
                return
            # A local group id cannot be re-bound by a remote peer.
            if any(s.db.fetchone("SELECT 1 FROM sync_group WHERE group_id=?", (manifest["group_id"],)) for s in self.stores.values()):
                fail("group_collision")
            with self.db.transaction(immediate=True) as c:
                c.execute("INSERT INTO sync_receive_group VALUES (?,?,?,?,'staged',X'')", (manifest["group_id"], value, self.cipher.seal(encode(manifest)), peer))

    def receive_change(self, peer, change):
        with self.runtime.access(), self.runtime.internal():
            self._owners(peer)
            exact(change, "actor_id partition seq group_id revision_id revision")
            identifier(change["group_id"])
            key = position(dict(stream=dict(actor_id=change["actor_id"], partition=change["partition"]), seq=change["seq"]))
            if key[0] == self.runtime.actor:
                fail("local_actor")
            r = normalize_revision(change["revision"])
            change = {**change, "revision": r}
            if len(encode(change)) > 256 * 1024 or r["workspace_id"] != self.runtime.workspace or partition_for(r["kind"]) != key[1] or r["schema_version"] != 1 or r["operation"] != "put" or len(r["parents"])>1 or revision_id(r) != change["revision_id"]:
                fail("unsupported_change")
            self._stream(*key[:2])
            value = _hash(b"nautilus/change/3\0", change)
            store = self.stores[key[1]]
            # Detect equivocation before checking the new manifest: an attacker
            # cannot avoid quarantine by supplying a different group id.
            for table in ("sync_inbox", "sync_journal"):
                old = store.db.fetchone(f"SELECT change_digest FROM {table} WHERE actor_id=? AND partition=? AND seq=?", key)
                if old is not None and old[0] != value:
                    self._quarantine(*key[:2])
            row, manifest = self._group(change["group_id"])
            member = next((m for m in manifest["members"] if position(m["position"]) == key), None)
            if member is None or member["revision_id"] != change["revision_id"] or member["change_digest"] != value:
                fail("manifest_membership")
            if row["state"] == "applied":
                return
            with store.db.transaction(immediate=True) as c:
                c.execute("INSERT OR IGNORE INTO sync_inbox VALUES (?,?,?,?,?,0)", (*key, value, store.cipher.seal(encode(change))))
                self._advance(c, *key[:2], "received", key[2])

    def receive_blob(self, peer, group, sha, raw):
        with self.runtime.access(), self.runtime.internal():
            self._owners(peer)
            row, manifest = self._group(group)
            if row["state"] == "applied":
                return  # Never reintroduce an already-erased applied payload.
            item = next((p for p in manifest["required_payloads"] if p["sha256"] == sha), None)
            if item is None or type(raw) is not bytes or len(raw) != item["byte_length"] or hashlib.sha256(raw).hexdigest() != sha:
                fail("blob_mismatch")
            if item["codec"] == "json" and encode(parse(raw)) != raw:
                fail("noncanonical_payload")
            with self.db.transaction(immediate=True) as c:
                c.execute("INSERT OR IGNORE INTO sync_receive_blob VALUES (?,?,?,?,?)", (group, sha, len(raw), item["codec"], self.cipher.seal(raw)))

    @staticmethod
    def _advance(c, actor, partition, phase, seq):
        c.execute("INSERT OR IGNORE INTO sync_cursor(actor_id,partition) VALUES (?,?)", (actor, partition))
        high = c.execute(f"SELECT {phase} FROM sync_cursor WHERE actor_id=? AND partition=?", (actor, partition)).fetchone()[0]
        if seq <= high:
            return
        ranges = [(r[0], r[1]) for r in c.execute("SELECT first_seq,last_seq FROM sync_sparse_range WHERE actor_id=? AND partition=? AND phase=?", (actor, partition, phase))]
        ranges.append((seq, seq)); merged = []
        for first, last in sorted(ranges):
            if merged and first <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(last, merged[-1][1]))
            else:
                merged.append((first, last))
        while merged and merged[0][0] <= high + 1:
            high = max(high, merged.pop(0)[1])
        c.execute("DELETE FROM sync_sparse_range WHERE actor_id=? AND partition=? AND phase=?", (actor, partition, phase))
        c.executemany("INSERT INTO sync_sparse_range VALUES (?,?,?,?,?)", [(actor, partition, phase, a, b) for a, b in merged])
        c.execute(f"UPDATE sync_cursor SET {phase}=? WHERE actor_id=? AND partition=?", (high, actor, partition))

    def _blob(self, group, sha):
        row = self.db.fetchone("SELECT content_cipher FROM sync_receive_blob WHERE group_id=? AND sha256=?", (group, sha))
        if row is None:
            fail("incomplete_payloads")
        return self.cipher.open(row[0])

    def _lookup(self, rid, incoming):
        if rid in incoming:
            return incoming[rid]["revision"], incoming[rid]["owner"]
        for store in self.stores.values():
            row = store.db.fetchone("SELECT r.revision_cipher,o.owner_id FROM sync_revision r JOIN sync_object_owner o ON o.kind=r.kind AND o.object_id=r.object_id WHERE revision_id=?", (rid,))
            if row:
                return parse(store.cipher.open(row[0])), row[1]
        fail("dependency_missing")

    def _prepare(self, row, manifest):
        owners = self._owners(row["peer_id"])
        group = manifest["group_id"]
        incoming, entries, needed = {}, [], {}
        applied_at=self.now()
        reverse = {v: k for k, v in self.runtime.owner_mapping.items()}
        for member in manifest["members"]:
            actor, partition, seq = position(member["position"])
            self._stream(actor, partition)
            store = self.stores[partition]
            inbox = store.db.fetchone("SELECT change_cipher FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?", (actor, partition, seq))
            if inbox is None:
                fail("incomplete_members")
            change = parse(store.cipher.open(inbox[0])); r = change["revision"]
            if change["group_id"] != group or _hash(b"nautilus/change/3\0", change) != member["change_digest"]:
                fail("manifest_membership")
            body = parse(self._blob(group, r["payload"]["sha256"]))
            adapter(r["kind"]).validate_payload(r, body)
            if body["owner_id"] not in owners:
                fail("owner_unauthorized")
            owner = reverse[body["owner_id"]]
            old = store.db.fetchone("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?", (r["kind"], r["object_id"]))
            if old and old[0] != owner:
                fail("owner_collision")
            self.runtime.check_revision(r, owner)
            item = dict(change=change, revision=r, owner=owner, selected=False,applied_at=applied_at)
            if change["revision_id"] in incoming:
                fail("duplicate_revision")
            incoming[change["revision_id"]] = item; entries.append(item)
            for p in [r["payload"], *adapter(r["kind"]).required_blobs(r, body)]:
                raw = self._blob(group, p["sha256"])
                if len(raw) != p["byte_length"] or hashlib.sha256(raw).hexdigest() != p["sha256"]:
                    fail("blob_mismatch")
                if p["sha256"] in needed and needed[p["sha256"]] != p:
                    fail("blob_descriptor_collision")
                needed[p["sha256"]] = p
        if sorted(needed.values(), key=encode) != sorted(manifest["required_payloads"], key=encode):
            fail("manifest_payloads")
        # Complete dependency and lineage checks precede ANY business commit.
        for item in entries:
            r, owner = item["revision"], item["owner"]
            body = parse(self._blob(group, r["payload"]["sha256"]))
            for parent in r["parents"]:
                prior, prior_owner = self._lookup(parent, incoming)
                if (prior["kind"], prior["object_id"], prior_owner) != (r["kind"], r["object_id"], owner):
                    fail("parent_mismatch")
            roots = set()
            for ref in r["refs"]:
                prior, prior_owner = self._lookup(ref["revision_id"], incoming)
                if (prior["kind"], prior["object_id"], prior_owner) != (ref["kind"], ref["object_id"], owner):
                    fail("reference_mismatch")
                self.runtime.check_revision(prior, owner)
                if ref["role"] == "content":
                    roots.add((ref["kind"], ref["object_id"]))
                    roots.update((v["kind"], v["object_id"]) for v in prior["lineage"])
            if r["kind"] == "material_version":
                roots.add(("material_root", body["material_id"]))
            if r["kind"] == "ordinary_answer":
                roots.update(("material_root", value) for value in (body["snapshot"].get("source_scope") or {}).get("material_ids", []))
            if r['kind']=='learning_stream':
                roots.update(('learning_artifact',v['artifact_id']) for v in body['private_content'])
                for parent in r['parents']:
                    prior,_=self._lookup(parent,incoming)
                    roots.update((v['kind'],v['object_id']) for v in prior['lineage'])
                self._learning_references(body,r,incoming,owner)
            if not roots <= {(v["kind"], v["object_id"]) for v in r["lineage"]}:
                fail("lineage_incomplete")
            if r["kind"] in domains.KIND_PARTITIONS:
                expected = domains.required_references(body, r["kind"])
                actual = {(v["kind"], v["object_id"], v["role"]) for v in r["refs"]}
                if not expected <= actual:
                    fail("references_incomplete")
                self._history_references(body, r, incoming, actual)
        # Topological sort includes references: SQL parents in each partition
        # are projected first; cross-partition visibility is protected by gate.
        ordered, remaining = [], dict(incoming)
        while remaining:
            ready = [rid for rid, item in remaining.items() if not (set(item["revision"]["parents"]) | {v["revision_id"] for v in item["revision"]["refs"]}) & remaining.keys()]
            if not ready:
                fail("dependency_cycle")
            for rid in sorted(ready):
                ordered.append(remaining.pop(rid))
        # Compute final heads before deciding any projection. Concurrent heads
        # retain the previous local selection; clocks never choose a winner.
        objects = {}
        for item in ordered:
            r = item["revision"]; key = item["change"]["partition"], r["kind"], r["object_id"]
            objects.setdefault(key, []).append(item)
        for (partition, kind, object_id), values in objects.items():
            store = self.stores[partition]
            heads = store.heads(kind, object_id)
            for item in values:
                if store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?',(item['change']['revision_id'],)):
                    continue
                heads.difference_update(item["revision"]["parents"])
                heads.add(item["change"]["revision_id"])
            if len(heads) == 1:
                selected = next(iter(heads))
                for item in values:
                    rid=item['change']['revision_id']
                    # Event suffixes require every unseen ancestor, in order.
                    item["selected"] = (rid == selected or kind=='learning_stream') and not store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?',(rid,))
        # Trial projections are rolled back before persisting the coordinator.
        # Reject immutable collisions/local active jobs without trapping a
        # healthy workspace behind a permanently unapplicable recovery plan.
        for partition, store in self.stores.items():
            with store.db.transaction(immediate=True) as c:
                c.execute("SAVEPOINT sync_projection_preflight")
                for item in ordered:
                    if item['selected'] and item['change']['partition']==partition:
                        self._project(c,group,item)
                c.execute("ROLLBACK TO sync_projection_preflight")
                c.execute("RELEASE sync_projection_preflight")
        return ordered

    def _body(self,rid,incoming):
        revision,_=self._lookup(rid,incoming)
        if rid in incoming:
            return parse(self._blob(incoming[rid]['change']['group_id'],revision['payload']['sha256']))
        store=self.stores[partition_for(revision['kind'])]
        row=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],))
        if row is None:fail('dependency_payload_missing')
        return parse(store.cipher.open(row[0]))

    def _represented(self,rid,incoming,seen=None):
        from .sync_learning_stream import represented_objects
        seen=set() if seen is None else seen
        if rid in seen:fail('dependency_cycle')
        seen.add(rid)
        revision,_=self._lookup(rid,incoming)
        if revision['kind'] not in {'learning_stream','standard_package'}:
            return {(revision['kind'],revision['object_id'])}
        result=represented_objects(self._body(rid,incoming))
        for parent in revision['parents']:
            result.update(self._represented(parent,incoming,set(seen)))
        return result

    def _learning_references(self,body,r,incoming,owner):
        from .sync_learning_stream import logical_dependencies,represented_objects
        if bool(body['base'])!=bool(r['parents']):fail('learning_parent')
        represented=represented_objects(body)
        for parent in r['parents']:
            prior=self._body(parent,incoming)
            if (prior['through_version']!=body['events'][0]['aggregate_version']-1
                or prior['events'][-1]['event_id']!=body['base']['event_id']):
                fail('learning_parent')
            represented.update(self._represented(parent,incoming))
        for dependency in logical_dependencies(body):
            key=dependency['kind'],dependency['object_id']
            if key in represented:continue
            if not any(ref['role']==dependency['role'] and key in self._represented(ref['revision_id'],incoming) for ref in r['refs']):
                fail('learning_reference_incomplete')
        if body['aggregate_type']=='goal' and not body['base']:
            key=('learning_goal',body['aggregate_id'])
            if not any(ref['role']=='organization' and key in self._represented(ref['revision_id'],incoming) for ref in r['refs']):
                fail('learning_creation_anchor')

    def _history_references(self, body, revision, incoming, actual):
        if revision["kind"] != "ordinary_answer":
            return
        for message in domains.history_message_ids(body):
            matches = [];known=False
            expected_owner=next(k for k,v in self.runtime.owner_mapping.items() if v==body['owner_id'])
            for rid, entry in incoming.items():
                if entry["revision"]["kind"] == "ordinary_answer":
                    other = parse(self._blob(entry["change"]["group_id"], entry["revision"]["payload"]["sha256"]))
                    if any(m['id']==message for m in other['messages']):
                        if entry['owner']!=expected_owner:
                            fail('history_owner_mismatch')
                        known=True
                    if other["response_message_id"] == message:
                        matches.append(other["id"])
            row = self.stores["main"].db.fetchone("SELECT id FROM ai_run WHERE response_message_id=?", (message,))
            if row:
                matches.append(row[0])
            if any(run != body["id"] and ("ordinary_answer", run, "content") not in actual for run in matches):
                fail("history_reference_incomplete")
            # Unknown history IDs might be user messages. Require that they are
            # present in this aggregate, a same-group aggregate or local history.
            known |= any(m["id"] == message for m in body["messages"])
            local=self.stores['main'].db.fetchone('SELECT c.identity_id FROM message m JOIN conversation c ON c.id=m.conversation_id WHERE m.id=?',(message,))
            if local:
                if local[0]!=expected_owner:
                    fail('history_owner_mismatch')
                known=True
            if not matches and not known:
                fail("history_dependency_missing")

    def apply(self, group):
        with self.runtime.access(), self.runtime.internal():
            row, manifest = self._group(group)
            if row["state"] == "applied":
                return
            entries = self._prepare(row, manifest)
            with self.db.transaction(immediate=True) as c:
                c.execute("UPDATE sync_receive_group SET state='applying',plan_cipher=? WHERE group_id=?", (self.cipher.seal(encode(entries)), group))
            self.runtime.gate.ready = False
            self.fault("receive_planned")
            self._finish(group, manifest, entries)
            self.runtime.gate.ready = True
            self.runtime.notify_commit()

    def recover(self):
        with self.runtime.internal():
            self.runtime.gate.ready = False
            self.runtime._load_fences()
            if any(f.get('status')!='complete' for f in self.runtime.fences):
                fail('purge_recovery_required')
            for row in self.db.fetchall("SELECT * FROM sync_receive_group WHERE state='applying' ORDER BY group_id"):
                manifest = parse(self.cipher.open(row["manifest_cipher"]))
                owners=self._owners(row["peer_id"])
                entries=parse(self.cipher.open(row["plan_cipher"]))
                for item in entries:
                    r=item['revision'];body=parse(self._blob(row['group_id'],r['payload']['sha256']))
                    adapter(r['kind']).validate_payload(r,body)
                    if body['owner_id'] not in owners or self.runtime.owner_mapping.get(item['owner'])!=body['owner_id']:
                        fail('owner_unauthorized')
                    for p in adapter(r['kind']).required_blobs(r,body):
                        raw=self._blob(row['group_id'],p['sha256'])
                        if len(raw)!=p['byte_length'] or hashlib.sha256(raw).hexdigest()!=p['sha256']:
                            fail('blob_mismatch')
                self._finish(row["group_id"], manifest, entries)
            self.runtime.gate.ready = True

    def _finish(self, group, manifest, entries):
        plan_digest = _hash(b"nautilus/remote-plan/3\0", entries)
        for item in entries:
            self._stream(item["change"]["actor_id"], item["change"]["partition"])
            self.runtime.check_revision(item["revision"], item["owner"])
        for partition in ("main", "learning"):
            relevant = [v for v in entries if v["change"]["partition"] == partition]
            if not relevant:
                continue
            store = self.stores[partition]
            with store.db.transaction(immediate=True) as c:
                marker = c.execute("SELECT plan_digest FROM sync_apply_marker WHERE group_id=?", (group,)).fetchone()
                if marker:
                    if marker[0] != plan_digest:
                        fail("recovery_plan_changed")
                    continue
                for item in relevant:
                    self._write(c, store, group, item)
                c.execute("INSERT INTO sync_apply_marker VALUES (?,?)", (group, plan_digest))
                c.execute("INSERT INTO sync_group VALUES (?,?,?,'planned')", (group, plan_digest, store.cipher.seal(encode(dict(manifest=manifest, receive_only=True)))))
            self.fault("receive_partition_" + partition)
        # All business partitions committed; only now publish forwarding and
        # applied cursors. Gate stays closed until every publication completes.
        for partition in ("main", "learning"):
            relevant = [v for v in entries if v["change"]["partition"] == partition]
            if not relevant:
                continue
            with self.stores[partition].db.transaction(immediate=True) as c:
                was=c.execute('SELECT state FROM sync_group WHERE group_id=?',(group,)).fetchone()
                c.execute("UPDATE sync_group SET state='published' WHERE group_id=?", (group,))
                if was and was[0]!='published':c.execute('UPDATE sync_transport_notify SET generation=generation+1 WHERE singleton=1')
                c.execute("UPDATE sync_journal SET published=1 WHERE group_id=?", (group,))
                for item in relevant:
                    ch = item["change"]; key = ch["actor_id"], partition, ch["seq"]
                    c.execute("UPDATE sync_inbox SET applied=1,change_cipher=X'' WHERE actor_id=? AND partition=? AND seq=?", key)
                    self._advance(c, *key[:2], "applied", key[2])
            self.fault("receive_publish_" + partition)
        with self.db.transaction(immediate=True) as c:
            c.execute("UPDATE sync_receive_group SET state='applied',plan_cipher=X'' WHERE group_id=?", (group,))
            c.execute("DELETE FROM sync_receive_blob WHERE group_id=?", (group,))
        self.fault("receive_complete")

    def _write(self, c, store, group, item):
        ch, r, owner = item["change"], item["revision"], item["owner"]
        rid = ch["revision_id"]
        raw = self._blob(group, r["payload"]["sha256"]); body = parse(raw)
        if item["selected"]:
            self._project(c,group,item)
            c.execute("INSERT INTO sync_selected VALUES (?,?,?) ON CONFLICT(kind,object_id) DO UPDATE SET revision_id=excluded.revision_id", (r["kind"], r["object_id"], rid))
        c.execute("INSERT OR IGNORE INTO sync_object_owner VALUES (?,?,?)", (r["kind"], r["object_id"], owner))
        already_known=c.execute('SELECT 1 FROM sync_revision WHERE revision_id=?',(rid,)).fetchone() is not None
        c.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)", (rid, r["kind"], r["object_id"], store.cipher.seal(encode(r))))
        for root in r["lineage"]:
            c.execute("INSERT OR IGNORE INTO sync_lineage VALUES (?,?,?,?)", (rid, owner, root["kind"], root["object_id"]))
        if not already_known:
            for parent in r["parents"]:
                c.execute("DELETE FROM sync_head WHERE kind=? AND object_id=? AND revision_id=?", (r["kind"], r["object_id"], parent))
            c.execute("INSERT OR IGNORE INTO sync_head VALUES (?,?,?)", (r["kind"], r["object_id"], rid))
        for p in [r["payload"], *adapter(r["kind"]).required_blobs(r, body)]:
            data = self._blob(group, p["sha256"])
            c.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)", (p["sha256"], len(data), p["codec"], store.cipher.seal(data)))
            c.execute("INSERT OR IGNORE INTO sync_payload_use VALUES (?,?,?,?,1)", (group, p["sha256"], rid, store.cipher.seal(encode(r))))
        c.execute("INSERT INTO sync_journal VALUES (?,?,?,?,?,?,?,0)", (ch["actor_id"], ch["partition"], ch["seq"], group, rid, _hash(b"nautilus/change/3\0", ch), store.cipher.seal(encode(ch))))

    def _project(self,c,group,item):
        r=item['revision'];body=parse(self._blob(group,r['payload']['sha256']))
        options={'applied_at':item['applied_at']} if r['kind']=='reminder_preferences' else {}
        if r['kind']=='business_setting':
            options['cipher']=self.main.cipher
        adapter(r['kind']).project(c,r,body,item['owner'],lambda sha:self._blob(group,sha),**options)

    def frontier(self, actor, partition):
        with self.runtime.access():
            row = self._stream(actor, partition)
            return {"received": row["received"] if row else 0, "applied": row["applied"] if row else 0,
                    "ranges": [dict(r) for r in self.stores[partition].db.fetchall("SELECT phase,first_seq,last_seq FROM sync_sparse_range WHERE actor_id=? AND partition=? ORDER BY phase,first_seq", (actor, partition))]}

    def export_manifest(self, peer, group):
        """Authorized metadata only; never eagerly load all group blobs."""
        with self.runtime.access():
            owners=self._owners(peer)
            manifest=None
            for store in self.stores.values():
                row=store.db.fetchone("SELECT plan_cipher,state FROM sync_group WHERE group_id=?",(group,))
                if row:
                    if row['state']!='published' or not row['plan_cipher']:
                        fail('group_unavailable')
                    value=parse(store.cipher.open(row['plan_cipher']))['manifest']
                    if manifest is not None and manifest!=value:
                        fail('manifest_collision')
                    manifest=value
            if manifest is None:
                fail('group_unavailable')
            changes=[];blobs={}
            for member in manifest['members']:
                actor,partition,seq=position(member['position'])
                self._stream(actor,partition)
                found=self.runtime.export_range(partition,seq,seq,actor=actor)
                if len(found)!=1 or _hash(b'nautilus/change/3\0',found[0])!=member['change_digest']:
                    fail('group_unavailable')
                ch=found[0];r=ch['revision'];store=self.stores[partition]
                owner=store.db.fetchone('SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?',(r['kind'],r['object_id']))
                if owner is None or self.runtime.owner_mapping[owner[0]] not in owners:
                    fail('owner_unauthorized')
                changes.append(ch)
            return manifest,changes

    def export_blob(self,peer,group,sha):
        with self.runtime.access():
            manifest,_=self.export_manifest(peer,group)
            item=next((p for p in manifest['required_payloads'] if p['sha256']==sha),None)
            if item is None:fail('blob_unauthorized')
            from .content_resources import ensure_capacity
            ensure_capacity(item['byte_length'])
            for store in self.stores.values():
                row=store.db.fetchone('SELECT p.content_cipher FROM sync_payload p JOIN sync_payload_use u ON u.sha256=p.sha256 WHERE p.sha256=? AND u.group_id=? AND u.finalized=1',(sha,group))
                if row:
                    raw=store.cipher.open(row[0])
                    if len(raw)!=item['byte_length'] or hashlib.sha256(raw).hexdigest()!=sha:fail('blob_mismatch')
                    return raw
            fail('incomplete_payloads')

    def export_group(self,peer,group):
        with self.runtime.access():
            manifest,changes=self.export_manifest(peer,group)
            return manifest,changes,{p['sha256']:self.export_blob(peer,group,p['sha256']) for p in manifest['required_payloads']}
