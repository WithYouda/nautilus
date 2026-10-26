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
from . import sync_history_store as history


HISTORY_KINDS = frozenset({'learning_stream', 'learning_evidence_stream'})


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
    from .sync_snapshot_selection import wrap
    return wrap(kind,_adapter(kind))


def _adapter(kind):
    typed = _typed_adapter(kind)
    if typed is not None:
        return typed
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


def _typed_adapter(kind):
    if kind in {"verification", "question_discussion", "targeted_practice", "legacy_plan",
                "legacy_study_session", "display_profile", "dashboard_layout", "learning_analysis_run",
                "learning_completion", "learning_delayed_follow_up", "learning_evidence_stream",
                "material_version", "material_membership", "material_ocr", "reading_state", "learning_room_link", "verification_submission_source",
                "coach_reminder", "learning_return_review", "learning_usage_event", "conversation", "ordinary_answer",
                "conversation_identity", "conversation_title_run", "coach_conversation_role", "criterion_availability", "verification_identity"}:
        from .sync_domain_capture import adapter as typed
        return typed(kind)
    return None


def partition_for(kind):
    typed = _typed_adapter(kind)
    if typed is not None:
        return typed.PARTITION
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
            owners = self._owners(peer)
            exact(change, "actor_id partition seq group_id revision_id revision")
            identifier(change["group_id"])
            key = position(dict(stream=dict(actor_id=change["actor_id"], partition=change["partition"]), seq=change["seq"]))
            if key[0] == self.runtime.actor:
                fail("local_actor")
            r = normalize_revision(change["revision"])
            change = {**change, "revision": r}
            schemas = {1, getattr(adapter(r['kind']), 'SCHEMA_VERSION', 1)}
            if r['kind'] == 'learning_stream':schemas.update({2,5,6})
            from .sync_snapshot_selection import supported
            if supported(r['kind']):schemas.add(6)
            from .sync_native_history import KINDS as NATIVE_KINDS
            if r['kind'] in NATIVE_KINDS:schemas.add(5)
            if r['kind'] == 'learning_evidence_stream':schemas.add(4)
            if r['kind'] == 'legacy_study_session':schemas.add(2)
            if r['kind'] in HISTORY_KINDS:schemas.discard(3)
            resolvable={'learning_stream','business_setting','reading_state','criterion_availability','display_profile','dashboard_layout','conversation','material_membership','reminder_preferences'}
            operation_ok=(r['operation']=='put' and len(r['parents'])<=1 or
                          r['operation']=='resolve' and r['kind'] in resolvable and len(r['parents'])>=2)
            if len(encode(change)) > 256 * 1024 or r["workspace_id"] != self.runtime.workspace or partition_for(r["kind"]) != key[1] or r["schema_version"] not in schemas or not operation_ok or revision_id(r) != change["revision_id"]:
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
                return  # Includes legacy local erasure without a V3 fence.
            disposed = self._disposition(member, manifest, owners)
            if disposed is not None:
                if (disposed["object"] != dict(kind=r["kind"], object_id=r["object_id"])
                        or disposed["lineage_path"][0] not in [dict(kind=r["kind"], object_id=r["object_id"]), *r["lineage"]]):
                    self._quarantine(*key[:2])
                return  # A late original batch never restores a disposed body.
            purges = getattr(self.runtime, "purges", None)
            if purges is not None:
                purges.check_revision(r,admission=True)
            with store.db.transaction(immediate=True) as c:
                prior=c.execute('SELECT revision_cipher FROM sync_received_revision WHERE revision_id=?',(change['revision_id'],)).fetchone()
                if prior is not None and parse(store.cipher.open(prior[0]))!=r:fail('revision_collision')
                c.execute('INSERT OR IGNORE INTO sync_received_revision VALUES (?,?,?,?)',
                    (change['revision_id'],r['kind'],r['object_id'],store.cipher.seal(encode(r))))
                c.execute("INSERT OR IGNORE INTO sync_inbox VALUES (?,?,?,?,?,0)", (*key, value, store.cipher.seal(encode(change))))
                self._advance(c, *key[:2], "received", key[2])

    def _proof_member(self, proof, manifest, owners):
        from .sync_redaction import validate_proof
        self._proof_shape(proof)
        if len(encode(proof)) > 256 * 1024:
            fail("redaction_limit")
        identifier(proof["purge_id"])
        purges = getattr(self.runtime, "purges", None)
        fence = purges.ledger.get_fence(proof["purge_id"]) if purges is not None else None
        if fence is None:
            fail("redaction_fence_required")
        validate_proof(proof, fence, manifest=manifest)
        key = position(proof["position"])
        kind, object_id = proof["object"]["kind"], proof["object"]["object_id"]
        # A never-seen object's path relies on paired content authority and the
        # registered typed closure; arbitrary kinds cannot skip a stream hole.
        if proof["workspace_id"] != self.runtime.workspace or partition_for(kind) != key[1]:
            fail("redaction_object")
        owner = self.stores[key[1]].db.fetchone(
            "SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?", (kind, object_id))
        if owner is not None and self.runtime.owner_mapping.get(owner[0]) not in owners:
            fail("owner_unauthorized")
        return manifest["members"][proof["group_member_index"]]

    @staticmethod
    def _proof_shape(proof):
        fields = 'workspace_id position group_id revision_id object purge_id lineage_path group_member_index'
        exact(proof, fields + ' proof_version replacement' if isinstance(proof, dict) and 'replacement' in proof else fields)

    def _disposition(self, member, manifest, owners):
        key = position(member["position"])
        row = self.stores[key[1]].db.fetchone(
            "SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?", key)
        if row is None:
            return None
        proof = parse(row[0].encode())
        verified = self._proof_member(proof, manifest, owners)
        if verified != member or position(proof["position"]) != key:
            fail("redaction_membership")
        return proof

    @staticmethod
    def _member_change(change, member, manifest):
        if (change["group_id"] != manifest["group_id"]
                or position(dict(stream=dict(actor_id=change["actor_id"], partition=change["partition"]), seq=change["seq"])) != position(member["position"])
                or change["revision_id"] != member["revision_id"]
                or _hash(b"nautilus/change/3\0", change) != member["change_digest"]):
            fail("manifest_membership")

    def receive_redaction(self, peer, proof):
        """Receive a verified body-free member; only the group can apply it."""
        with self.runtime.access(), self.runtime.internal():
            owners = self._owners(peer)
            self._proof_shape(proof)
            identifier(proof["group_id"])
            row, manifest = self._group(proof["group_id"])
            member = self._proof_member(proof, manifest, owners)
            key = position(proof["position"])
            self._stream(*key[:2])
            store = self.stores[key[1]]
            prior = store.db.fetchone("SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?", key)
            if prior is not None:
                old = parse(prior[0].encode())
                if any(old[field] != proof[field] for field in ("workspace_id", "position", "group_id", "revision_id", "object")):
                    self._quarantine(*key[:2])
                self._proof_member(old, manifest, owners)
                if old.get('replacement') and not proof.get('replacement'):
                    return old  # A delayed body-free proof cannot discard a safe view.
            for table in ("sync_inbox", "sync_journal"):
                columns = "change_digest,change_cipher,group_id,revision_id" if table == "sync_journal" else "change_digest,change_cipher"
                old = store.db.fetchone(f"SELECT {columns} FROM {table} WHERE actor_id=? AND partition=? AND seq=?", key)
                if old is None:
                    continue
                if (old[0] != member["change_digest"] or table == "sync_journal"
                        and (old[2], old[3]) != (manifest["group_id"], member["revision_id"])):
                    self._quarantine(*key[:2])
                if old[1]:
                    change = parse(store.cipher.open(old[1]))
                    self._member_change(change, member, manifest)
                    r = change["revision"]
                    root = proof["lineage_path"][0]
                    if (proof["object"] != dict(kind=r["kind"], object_id=r["object_id"])
                            or root not in [dict(kind=r["kind"], object_id=r["object_id"]), *r["lineage"]]):
                        fail("redaction_lineage")
            applied = int(row["state"] == "applied")
            with store.db.transaction(immediate=True) as c:
                c.execute("INSERT INTO sync_redaction VALUES (?,?,?,?) ON CONFLICT(actor_id,partition,seq) DO UPDATE SET proof_json=excluded.proof_json", (*key, encode(proof).decode()))
                c.execute("""INSERT INTO sync_inbox VALUES (?,?,?,?,X'',?)
                    ON CONFLICT(actor_id,partition,seq) DO UPDATE SET change_cipher=X'',applied=max(applied,excluded.applied)""",
                          (*key, member["change_digest"], applied))
                c.execute("UPDATE sync_journal SET change_cipher=X'' WHERE actor_id=? AND partition=? AND seq=?", key)
                self._advance(c, *key[:2], "received", key[2])
            return proof

    def _proofs(self, manifest, owners):
        return [proof for member in manifest['members'] if (proof := self._disposition(member, manifest, owners)) is not None]

    def _safe_payloads(self, manifest, owners):
        return {proof['replacement']['revision']['payload']['sha256']: proof['replacement']['revision']['payload']
                for proof in self._proofs(manifest, owners) if proof.get('replacement')}

    def pending_payloads(self, peer, group):
        """Admit only known surviving members and explicit safe proof bodies."""
        with self.runtime.access(), self.runtime.internal():
            owners=self._owners(peer);_,manifest=self._group(group)
            live=self._safe_payloads(manifest,owners)
            for member in manifest['members']:
                if self._disposition(member,manifest,owners) is not None:continue
                key=position(member['position']);store=self.stores[key[1]]
                row=store.db.fetchone('SELECT change_cipher FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',key)
                if row is None or not row[0]:fail('incomplete_members')
                change=parse(store.cipher.open(row[0]));self._member_change(change,member,manifest)
                revision=change['revision']
                purges=getattr(self.runtime,'purges',None)
                if purges is not None:purges.check_revision(revision,admission=True)
                live[revision['payload']['sha256']]=revision['payload']
                payload=self.db.fetchone('SELECT content_cipher FROM sync_receive_blob WHERE group_id=? AND sha256=?',
                    (group,revision['payload']['sha256']))
                if payload is not None:
                    body=parse(self.cipher.open(payload[0]));adapter(revision['kind']).validate_payload(revision,body)
                    if body['owner_id'] not in owners:fail('owner_unauthorized')
                    live.update((value['sha256'],value) for value in adapter(revision['kind']).required_blobs(revision,body))
            return live

    def receive_blob(self, peer, group, sha, raw):
        with self.runtime.access(), self.runtime.internal():
            owners = self._owners(peer)
            row, manifest = self._group(group)
            safe = self._safe_payloads(manifest, owners)
            if row["state"] == "applied" and sha not in safe:
                return  # Never reintroduce an already-erased applied payload.
            item = safe.get(sha) or next((p for p in manifest["required_payloads"] if p["sha256"] == sha), None)
            if item is None or type(raw) is not bytes or len(raw) != item["byte_length"] or hashlib.sha256(raw).hexdigest() != sha:
                fail("blob_mismatch")
            purges = getattr(self.runtime, "purges", None)
            if (purges is not None and purges.all_fences()
                    or any(self._disposition(member, manifest, owners) is not None for member in manifest["members"])):
                live = self.pending_payloads(peer,group) if row['state']!='applied' else dict(safe)
                if live.get(sha) != item:
                    fail("blob_unauthorized")
            if item["codec"] == "json" and encode(parse(raw)) != raw:
                fail("noncanonical_payload")
            if item['codec']=='json' and sha not in safe and purges is not None:
                for member in manifest['members']:
                    actor,partition,seq=position(member['position'])
                    pending=self.stores[partition].db.fetchone('SELECT change_cipher FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',
                        (actor,partition,seq))
                    if pending and pending[0]:
                        revision=parse(self.stores[partition].cipher.open(pending[0]))['revision']
                        if revision['payload']['sha256']==sha:purges.check_body(revision,parse(raw))
            with self.db.transaction(immediate=True) as c:
                c.execute("INSERT OR IGNORE INTO sync_receive_blob VALUES (?,?,?,?,?)", (group, sha, len(raw), item["codec"], self.cipher.seal(raw)))
            if row['state'] == 'applied':
                self._refresh_history(row, manifest, sha)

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
        rid = self._resolved(rid, incoming)
        if rid in incoming:
            return incoming[rid]["revision"], incoming[rid]["owner"]
        for store in self.stores.values():
            row = store.db.fetchone("SELECT r.revision_cipher,o.owner_id FROM sync_revision r JOIN sync_object_owner o ON o.kind=r.kind AND o.object_id=r.object_id WHERE revision_id=?", (rid,))
            if row:
                return parse(store.cipher.open(row[0])), row[1]
        fail("dependency_missing")

    def _resolved(self, rid, incoming):
        for identifier, item in incoming.items():
            if item.get('safe') and item['proof']['revision_id'] == rid:
                return identifier
        return history.resolved_id(self.runtime, rid)

    def _base(self, body, kind, incoming):
        if not body.get('base'):
            return None
        event_id = body['base']['event_id']
        for rid, item in incoming.items():
            if item['revision']['kind'] != kind:
                continue
            value = parse(self._blob(item['change']['group_id'], item['revision']['payload']['sha256']))
            for entry in value.get('events',[]):
                event = entry.get('event', entry)
                if event.get('event_id' if kind == 'learning_stream' else 'id') == event_id:
                    return rid
        return history.base_revision(self.runtime, kind, event_id)

    def _parents(self, item, incoming):
        if item.get('safe'):
            source=item['proof']['replacement'].get('source_revision')
            if source is not None:
                return [self._resolved(value,incoming) for value in source['parents']]
            body = parse(self._blob(item['change']['group_id'], item['revision']['payload']['sha256']))
            base = self._base(body, item['revision']['kind'], incoming)
            if body.get('base') and base is None:
                fail('dependency_missing')
            if base == revision_id(item['revision']):fail('dependency_cycle')
            return [base] if base else []
        return [self._resolved(value, incoming) for value in item['revision']['parents']]

    def _check_stored_or_ordered(self, revision, owner, incoming):
        # Same-group parents are checked through incoming above, then become
        # real archives in the rollback preflight before strict admission here.
        if not any(self._resolved(parent,incoming) in incoming for parent in revision['parents']):
            self.runtime.check_revision(revision,owner)

    def _safe_entry(self, proof, manifest, owners, applied_at):
        revision = proof['replacement']['revision']
        payload = revision['payload']
        raw = self._blob(manifest['group_id'], payload['sha256'])
        if len(raw) != payload['byte_length'] or hashlib.sha256(raw).hexdigest() != payload['sha256']:
            fail('blob_mismatch')
        body = parse(raw)
        history.validate(self.runtime, proof, body)
        if body['owner_id'] not in owners:fail('owner_unauthorized')
        owner = next(key for key, value in self.runtime.owner_mapping.items() if value == body['owner_id'])
        actor, part, seq = position(proof['position'])
        known = self.stores[part].db.fetchone('SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?',
            (revision['kind'], revision['object_id']))
        if known is not None and known[0] != owner:fail('owner_collision')
        member = manifest['members'][proof['group_member_index']]
        return dict(disposed=True, safe=True, proof=proof, change_digest=member['change_digest'], revision=revision,
                    owner=owner, selected=False, applied_at=applied_at,
                    change=dict(actor_id=actor, partition=part, seq=seq, group_id=manifest['group_id'], revision_id=member['revision_id']))

    def _prepare(self, row, manifest):
        owners = self._owners(row["peer_id"])
        group = manifest["group_id"]
        incoming, entries, needed, disposed, safe_payloads = {}, [], {}, [], {}
        applied_at=self.now()
        reverse = {v: k for k, v in self.runtime.owner_mapping.items()}
        for member in manifest["members"]:
            actor, partition, seq = position(member["position"])
            self._stream(actor, partition)
            store = self.stores[partition]
            inbox = store.db.fetchone("SELECT change_cipher,change_digest FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?", (actor, partition, seq))
            if inbox is None:
                fail("incomplete_members")
            if inbox[1] != member["change_digest"]:
                self._quarantine(actor, partition)
            proof = self._disposition(member, manifest, owners)
            if proof is not None:
                if inbox[0]:
                    fail("redaction_cleanup_required")
                if proof.get('replacement'):
                    item = self._safe_entry(proof, manifest, owners, applied_at)
                    rid = revision_id(item['revision'])
                    if rid in incoming:fail('duplicate_revision')
                    incoming[rid] = item; entries.append(item)
                    safe_payloads[item['revision']['payload']['sha256']] = item['revision']['payload']
                elif proof['object']['kind'] in HISTORY_KINDS:
                    fail('history_replacement_required')
                else:
                    disposed.append(dict(disposed=True, proof=proof, change_digest=member["change_digest"],
                                     change=dict(actor_id=actor, partition=partition, seq=seq, group_id=group,
                                                 revision_id=member["revision_id"])))
                continue
            change = parse(store.cipher.open(inbox[0])); r = change["revision"]
            self._member_change(change, member, manifest)
            body = parse(self._blob(group, r["payload"]["sha256"]))
            adapter(r["kind"]).validate_payload(r, body)
            if hasattr(self.runtime,'purges'):self.runtime.purges.check_body(r,body)
            if body["owner_id"] not in owners:
                fail("owner_unauthorized")
            owner = reverse[body["owner_id"]]
            old = store.db.fetchone("SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?", (r["kind"], r["object_id"]))
            if old and old[0] != owner:
                fail("owner_collision")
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
        declared = {item["sha256"]: item for item in manifest["required_payloads"]}
        if (any(declared.get(sha) != value for sha, value in needed.items())
                or not disposed and not safe_payloads and needed != declared):
            fail("manifest_payloads")
        # Complete dependency and lineage checks precede ANY business commit.
        for item in entries:
            r, owner = item["revision"], item["owner"]
            if not item.get('safe'):self._check_stored_or_ordered(r,owner,incoming)
            body = parse(self._blob(group, r["payload"]["sha256"]))
            parents = self._parents(item, incoming)
            for parent in parents:
                prior, prior_owner = self._lookup(parent, incoming)
                if (prior["kind"], prior["object_id"], prior_owner) != (r["kind"], r["object_id"], owner):
                    fail("parent_mismatch")
            roots = set()
            for ref in r["refs"]:
                prior, prior_owner = self._lookup(ref["revision_id"], incoming)
                if (prior["kind"], prior["object_id"], prior_owner) != (ref["kind"], ref["object_id"], owner):
                    fail("reference_mismatch")
                self._check_stored_or_ordered(prior,owner,incoming)
                if ref["role"] == "content":
                    roots.add((ref["kind"], ref["object_id"]))
                    roots.update(self._reference_roots(r,body,ref,prior,incoming))
            if r["kind"] == "material_version" and r['schema_version']==1:
                roots.add(("material_root", body["material_id"]))
            if r["kind"] == "ordinary_answer" and r['schema_version'] == 1:
                roots.update(("material_root", value) for value in (body["snapshot"].get("source_scope") or {}).get("material_ids", []))
            if r['kind']=='learning_stream' and r['schema_version']!=6:
                if r['schema_version'] in {2, 3, 5}:
                    roots.update(('learning_artifact',v['row']['artifact_id']) for v in body['private_content'] if v['source_table']=='learning_raw_artifact')
                else:
                    roots.update(('learning_artifact',v['artifact_id']) for v in body['private_content'])
                for parent in parents:
                    prior,_=self._lookup(parent,incoming)
                    roots.update((v['kind'],v['object_id']) for v in prior['lineage'])
                self._learning_references(body,r,incoming,owner,parents=parents)
            if r['kind']=='learning_stream' and r['schema_version']==6:
                from .sync_learning_resolution import validate_selection
                chosen=validate_selection(r,body,lambda rid:self._logical_archive(rid,incoming))
                if r['refs'] or r['lineage']:
                    fail('resolution_references')
            typed=_typed_adapter(r['kind'])
            from .sync_snapshot_selection import is_selection,checked_archive
            if is_selection(r):
                checked_archive(self.runtime,r,body,owner,lambda rid:self._logical_archive(rid,incoming))
            elif typed is not None:
                self._typed_references(body,r,incoming)
                if hasattr(typed,'lineage'):roots.update(typed.lineage(r['kind'],body))
            if not roots <= {(v["kind"], v["object_id"]) for v in r["lineage"]}:
                fail("lineage_incomplete")
            if typed is None and r["kind"] in domains.KIND_PARTITIONS:
                expected = domains.required_references(body, r["kind"])
                actual = {(v["kind"], v["object_id"], v["role"]) for v in r["refs"]}
                if not expected <= actual:
                    fail("references_incomplete")
                self._history_references(body, r, incoming, actual)
        # Topological sort includes references: SQL parents in each partition
        # are projected first; cross-partition visibility is protected by gate.
        ordered, remaining = [], dict(incoming)
        while remaining:
            ready = [rid for rid, item in remaining.items() if not (set(self._parents(item, incoming)) | {self._resolved(v['revision_id'], incoming) for v in item['revision']['refs']}) & remaining.keys()]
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
                rid = revision_id(item['revision'])
                if store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?',(rid,)):
                    continue
                heads.difference_update(self._parents(item, incoming))
                if item.get('safe'):
                    prior = history.resolved_id(self.runtime, item['proof']['revision_id'])
                    source_known = store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?', (prior,))
                    matching = bool(heads & {prior, item['proof']['revision_id']})
                    heads.difference_update({prior, item['proof']['revision_id']})
                    item['historical_only'] = bool(source_known and not matching)
                    if item['historical_only']:continue
                heads.add(rid)
            if len(heads) == 1:
                selected = next(iter(heads))
                for item in values:
                    rid=revision_id(item['revision'])
                    # Event suffixes require every unseen ancestor, in order.
                    item["selected"] = not item.get('historical_only') and (rid == selected or kind in HISTORY_KINDS) and not store.db.fetchone('SELECT 1 FROM sync_revision WHERE revision_id=?',(rid,))
        self._conversation_identities(entries)
        self._verification_identities(entries)
        # Trial projections are rolled back before persisting the coordinator.
        # Reject immutable collisions/local active jobs without trapping a
        # healthy workspace behind a permanently unapplicable recovery plan.
        for partition, store in self.stores.items():
            with store.db.transaction(immediate=True) as c:
                c.execute("SAVEPOINT sync_projection_preflight")
                for item in ordered:
                    if item['change']['partition']==partition:
                        if item.get('safe'):
                            self._write_safe(c, store, group, item, incoming, preflight=True)
                        else:
                            self._write(c,store,group,item)
                c.execute("ROLLBACK TO sync_projection_preflight")
                c.execute("RELEASE sync_projection_preflight")
        return ordered + disposed

    def _body(self,rid,incoming):
        rid=self._resolved(rid,incoming)
        revision,_=self._lookup(rid,incoming)
        if rid in incoming:
            return parse(self._blob(incoming[rid]['change']['group_id'],revision['payload']['sha256']))
        store=self.stores[partition_for(revision['kind'])]
        row=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],))
        if row is None:fail('dependency_payload_missing')
        return parse(store.cipher.open(row[0]))

    def _logical_archive(self,rid,incoming):
        resolved=self._resolved(rid,incoming)
        if resolved not in incoming:return history.archive_lookup(self.runtime,rid)
        item=incoming[resolved];proof=item.get('proof',{})
        original=proof.get('replacement',{}).get('source_revision')
        return item['revision'],self._body(resolved,incoming),None,original

    def _reference_roots(self,revision,body,ref,prior,incoming):
        from .sync_logical_lineage import scoped_roots
        from .sync_learning_stream import logical_dependencies
        from .sync_snapshot_selection import is_selection,selected_archive
        inherited=prior['lineage']
        if is_selection(prior):
            selected,_=selected_archive(prior,self._body(ref['revision_id'],incoming),lambda rid:self._logical_archive(rid,incoming))
            inherited=selected['lineage']
        if revision['kind']=='learning_stream':
            dependencies=[(v['kind'],v['object_id'],v['role']) for v in logical_dependencies(body)]
        else:
            typed=_typed_adapter(revision['kind'])
            if typed is None:return {(v['kind'],v['object_id']) for v in inherited}
            dependencies=(history.module(revision['kind'],body).dependencies(body)
                if revision['schema_version']==3 and revision['kind'] in HISTORY_KINDS
                else typed.dependencies(revision['kind'],body))
        represented=self._represented(ref['revision_id'],incoming)
        matched=[(kind,identifier) for kind,identifier,role in dependencies
                 if role=='content' and (kind,identifier) in represented]
        roots=set()
        for kind,identifier in matched:
            selected=scoped_roots(kind,identifier,prior,self._body(ref['revision_id'],incoming),
                                  lambda rid:self._logical_archive(rid,incoming))
            if selected is None:return {(v['kind'],v['object_id']) for v in inherited}
            roots.update(selected)
        return roots if matched else {(v['kind'],v['object_id']) for v in inherited}

    def _represented(self,rid,incoming,seen=None):
        from .sync_learning_stream import represented_objects
        rid=self._resolved(rid,incoming)
        seen=set() if seen is None else seen
        if rid in seen:fail('dependency_cycle')
        seen.add(rid)
        revision,_=self._lookup(rid,incoming)
        from .sync_snapshot_selection import is_selection,selected_archive
        if is_selection(revision):
            body=self._body(rid,incoming)
            selected_archive(revision,body,lambda pin:self._logical_archive(pin,incoming))
            return self._represented(body['selected_revision_id'],incoming,set(seen))
        kind=revision['kind'];typed=_typed_adapter(kind)
        if kind in {'learning_stream','standard_package'}:
            result=represented_objects(self._body(rid,incoming))
        elif typed is not None:
            result=set(typed.represented_objects(kind,self._body(rid,incoming)))
        elif kind=='ordinary_answer':
            body=self._body(rid,incoming)
            result={(kind,revision['object_id'])}|{('message',value['id']) for value in body['messages']}
        elif kind=='material_version':
            body=self._body(rid,incoming)
            result={(kind,revision['object_id']),('material_root',body['material_id'])}
        else:
            return {(revision['kind'],revision['object_id'])}
        if revision['schema_version']==3 and kind in history.TABLES:
            if kind in HISTORY_KINDS:
                parent=self._base(self._body(rid,incoming),kind,incoming)
                parents=[parent] if parent else []
            else:parents=[]  # A complete safe aggregate replaces its original body.
        else:
            parents=revision['parents']
        for parent in parents:
            result.update(self._represented(parent,incoming,set(seen)))
        return result

    def _typed_references(self,body,r,incoming):
        module=_typed_adapter(r['kind'])
        represented=module.represented_objects(r['kind'],body)
        refs = history.module(r['kind'],body).dependencies(body) if r['schema_version']==3 and r['kind'] in HISTORY_KINDS else module.dependencies(r['kind'],body)
        from .sync_domain_links import artifact_pins, contains_artifact_fact
        pins=artifact_pins(r['kind'],body)
        for kind,object_id,role in refs:
            key=kind,object_id
            if key in represented:
                continue
            if kind=='learning_artifact':
                for fact in pins.get(object_id,()):
                    if not any(ref['kind']=='learning_stream' and ref['role']==role and contains_artifact_fact(
                            ref['revision_id'],object_id,fact,lambda rid:self._logical_archive(rid,incoming)) for ref in r['refs']):
                        fail('artifact_fact_reference_missing')
            if kind=='material_root':
                if key not in {(value['kind'],value['object_id']) for value in r['lineage']}:
                    fail('lineage_incomplete')
                continue
            if not any(ref['role']==role and key in self._represented(ref['revision_id'],incoming) for ref in r['refs']):
                fail('references_incomplete')

    def _learning_references(self,body,r,incoming,owner,*,parents=None):
        from .sync_learning_stream import logical_dependencies,represented_objects
        parents=r['parents'] if parents is None else parents
        if bool(body['base'])!=bool(parents):fail('learning_parent')
        represented=represented_objects(body)
        from .sync_domain_links import artifact_pins, contains_artifact_fact
        pins=artifact_pins('learning_stream',body)
        for parent in parents:
            prior=self._body(parent,incoming)
            if prior.get('history_schema')==6:
                from .sync_learning_resolution import validate_selection
                metadata,_=self._lookup(parent,incoming)
                prior=validate_selection(metadata,prior,lambda rid:self._logical_archive(rid,incoming))['path'][-1][1]
            first = body['events'][0]['event'] if r['schema_version'] in {2,3,5} else body['events'][0]
            last = prior['events'][-1]['event'] if prior.get('history_schema') in {2,3,5} else prior['events'][-1]
            if (prior['through_version']!=first['aggregate_version']-1
                or last['event_id']!=body['base']['event_id']):
                fail('learning_parent')
            represented.update(self._represented(parent,incoming))
        for dependency in logical_dependencies(body):
            key=dependency['kind'],dependency['object_id']
            if key in represented:continue
            if dependency['kind']=='learning_artifact':
                for fact in pins.get(dependency['object_id'],()):
                    if not any(ref['kind']=='learning_stream' and ref['role']==dependency['role'] and contains_artifact_fact(
                            ref['revision_id'],dependency['object_id'],fact,lambda rid:self._logical_archive(rid,incoming)) for ref in r['refs']):
                        fail('artifact_fact_reference_missing')
            if not any(ref['role']==dependency['role'] and key in self._represented(ref['revision_id'],incoming) for ref in r['refs']):
                fail('learning_reference_incomplete')
        if body['aggregate_type']=='goal' and not body['base']:
            key=('learning_goal',body['aggregate_id'])
            if not any(ref['role']=='organization' and key in self._represented(ref['revision_id'],incoming) for ref in r['refs']):
                fail('learning_creation_anchor')

    def _verification_identities(self,entries,*,recovery=False):
        for item in entries:
            revision=item.get('revision',{})
            if revision.get('kind')!='verification_identity' or not item['selected']:continue
            existing=self.stores['learning'].db.fetchone('SELECT owner_id FROM learning_verification WHERE id=?',(revision['object_id'],))
            if existing is not None and not item.get('verification_companion'):continue
            candidates=[value for value in entries if value.get('revision',{}).get('kind')=='verification'
                and value['revision']['object_id']==revision['object_id'] and value['owner']==item['owner']
                and value['selected'] and value['change']['group_id']==item['change']['group_id']]
            if len(candidates)!=1:fail('dependency_missing')
            candidate=candidates[0];expected=dict(revision=candidate['revision'])
            if candidate.get('safe'):expected['proof']=candidate['proof']
            if recovery and item.get('verification_companion')!=expected:fail('recovery_plan_changed')
            item['verification_companion']=expected

    def _conversation_identities(self, entries):
        full={(item['revision']['object_id'],item['owner']) for item in entries
              if item['revision']['kind']=='conversation' and item['selected']}
        for item in entries:
            if item['revision']['kind']!='conversation_identity':continue
            identifier=item['revision']['object_id'];owner=item['owner']
            row=self.main.db.fetchone('SELECT identity_id FROM conversation WHERE id=?',(identifier,))
            if (identifier,owner) not in full and (row is None or row[0]!=owner):
                fail('conversation_identity_incomplete')

    def _write_safe(self,c,store,group,item,incoming,*,preflight=False):
        proof=item['proof'];revision=item['revision'];source=proof['revision_id']
        prior=history.resolved_id(self.runtime,source)
        source_known=c.execute('SELECT 1 FROM sync_revision WHERE revision_id=?',(prior,)).fetchone()
        body=parse(self._blob(group,revision['payload']['sha256']))
        rid=history.store(self.runtime,c,proof,body,item['owner'],replace_head=True)
        if not source_known:
            for parent in self._parents(item,incoming):
                c.execute('DELETE FROM sync_head WHERE kind=? AND object_id=? AND revision_id=?',(revision['kind'],revision['object_id'],parent))
            c.execute('INSERT OR IGNORE INTO sync_head VALUES (?,?,?)',(revision['kind'],revision['object_id'],rid))
        if item['selected']:
            history.project(self.runtime,c,proof,body,item['owner'])
            c.execute('INSERT INTO sync_selected VALUES (?,?,?) ON CONFLICT(kind,object_id) DO UPDATE SET revision_id=excluded.revision_id',
                      (revision['kind'],revision['object_id'],rid))

    def _refresh_history(self,row,manifest,sha):
        owners=self._owners(row['peer_id'])
        for proof in self._proofs(manifest,owners):
            if not proof.get('replacement') or proof['replacement']['revision']['payload']['sha256']!=sha:continue
            item=self._safe_entry(proof,manifest,owners,self.now())
            r=item['revision'];incoming={revision_id(r):item}
            for ref in r['refs']:
                prior,owner=self._lookup(ref['revision_id'],incoming)
                if (prior['kind'],prior['object_id'],owner)!=(ref['kind'],ref['object_id'],item['owner']):fail('reference_mismatch')
                self.runtime.check_revision(prior,owner)
            body=parse(self._blob(manifest['group_id'],sha))
            if r['kind']=='learning_stream':self._learning_references(body,r,incoming,item['owner'],parents=self._parents(item,incoming))
            else:self._typed_references(body,r,incoming)
            store=self.stores[item['change']['partition']]
            prior=history.resolved_id(self.runtime,proof['revision_id'])
            selected=store.db.fetchone('SELECT revision_id FROM sync_selected WHERE kind=? AND object_id=?',(r['kind'],r['object_id']))
            item['selected']=bool(selected and selected[0] in {prior,proof['revision_id']})
            with store.db.transaction(immediate=True) as c:
                self._write_safe(c,store,manifest['group_id'],item,incoming)
            with self.db.transaction(immediate=True) as c:
                c.execute('DELETE FROM sync_receive_blob WHERE group_id=? AND sha256=?',(manifest['group_id'],sha))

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
                    if item.get('disposed'):
                        continue  # _finish revalidates its durable proof below.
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
        row, _ = self._group(group)
        owners = self._owners(row["peer_id"])
        members = {position(member["position"]): member for member in manifest["members"]}
        incoming={revision_id(value['revision']):value for value in entries if 'revision' in value}
        seen = set()
        for item in entries:
            ch = item["change"]
            key = ch["actor_id"], ch["partition"], ch["seq"]
            self._stream(*key[:2])
            if key in seen or key not in members or ch["group_id"] != group or ch["revision_id"] != members[key]["revision_id"]:
                fail("recovery_plan_changed")
            seen.add(key)
            if item.get("disposed"):
                proof = self._disposition(members[key], manifest, owners)
                if proof != item["proof"] or item["change_digest"] != members[key]["change_digest"]:
                    fail("recovery_plan_changed")
                if item.get('safe'):
                    checked=self._safe_entry(proof,manifest,owners,item['applied_at'])
                    if checked['revision']!=item['revision'] or checked['owner']!=item['owner']:fail('recovery_plan_changed')
                elif proof['object']['kind'] in HISTORY_KINDS:
                    fail('history_replacement_required')
            else:
                self._member_change(ch, members[key], manifest)
                self._check_stored_or_ordered(item['revision'],item['owner'],incoming)
        if seen != set(members):
            fail("incomplete_members")
        self._verification_identities(entries,recovery=True)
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
                    if item.get("disposed"):
                        if item.get('safe'):
                            self._write_safe(c,store,group,item,incoming)
                        ch = item["change"]
                        key = ch["actor_id"], partition, ch["seq"]
                        old = c.execute("SELECT group_id,revision_id,change_digest FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?", key).fetchone()
                        expected = group, ch["revision_id"], item["change_digest"]
                        if old is not None and tuple(old) != expected:
                            fail("sequence_collision")
                        c.execute("INSERT OR IGNORE INTO sync_journal VALUES (?,?,?,?,?,?,X'',0)", (*key, *expected))
                    else:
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
        self.runtime.check_revision(r,owner)
        rid = ch["revision_id"]
        raw = self._blob(group, r["payload"]["sha256"]); body = parse(raw)
        c.execute("INSERT OR IGNORE INTO sync_object_owner VALUES (?,?,?)", (r["kind"], r["object_id"], owner))
        already_known=c.execute('SELECT 1 FROM sync_revision WHERE revision_id=?',(rid,)).fetchone() is not None
        c.execute("INSERT OR IGNORE INTO sync_revision VALUES (?,?,?,?)", (rid, r["kind"], r["object_id"], store.cipher.seal(encode(r))))
        for root in r["lineage"]:
            c.execute("INSERT OR IGNORE INTO sync_lineage VALUES (?,?,?,?)", (rid, owner, root["kind"], root["object_id"]))
        if not already_known:
            for parent in r["parents"]:
                c.execute("DELETE FROM sync_head WHERE kind=? AND object_id=? AND revision_id=?", (r["kind"], r["object_id"], history.resolved_id(self.runtime,parent)))
            c.execute("INSERT OR IGNORE INTO sync_head VALUES (?,?,?)", (r["kind"], r["object_id"], rid))
        for p in [r["payload"], *adapter(r["kind"]).required_blobs(r, body)]:
            data = self._blob(group, p["sha256"])
            c.execute("INSERT OR IGNORE INTO sync_payload VALUES (?,?,?,?)", (p["sha256"], len(data), p["codec"], store.cipher.seal(data)))
            c.execute("INSERT OR IGNORE INTO sync_payload_use VALUES (?,?,?,?,1)", (group, p["sha256"], rid, store.cipher.seal(encode(r))))
        history.event_archive(c,r,body)
        if r['kind']=='learning_evidence_stream' and r['schema_version']==5 and body.get('basis_revision_ids'):
            from .sync_native_evidence_continuation import validate_continuation
            validate_continuation(self.runtime,c,r,body)
        if r['kind']=='learning_stream' and (r['schema_version']==6 or not item['selected'] and not already_known):
            from .sync_core_branches import project as project_branch
            project_branch(self.runtime,c,r,body,owner,selected=item['selected'])
        elif item['selected']:
            self._project(c,group,item)
        if item['selected']:
            c.execute("INSERT INTO sync_selected VALUES (?,?,?) ON CONFLICT(kind,object_id) DO UPDATE SET revision_id=excluded.revision_id", (r['kind'],r['object_id'],rid))
        if r['kind']=='learning_evidence_stream' and r['schema_version']==4:
            from .sync_evidence_redaction import index_continuation
            index_continuation(self.runtime,c,r,body)
        c.execute('DELETE FROM sync_received_revision WHERE revision_id=?',(rid,))
        c.execute("INSERT INTO sync_journal VALUES (?,?,?,?,?,?,?,0)", (ch["actor_id"], ch["partition"], ch["seq"], group, rid, _hash(b"nautilus/change/3\0", ch), store.cipher.seal(encode(ch))))

    def _project(self,c,group,item):
        r=item['revision'];body=parse(self._blob(group,r['payload']['sha256']))
        from .sync_snapshot_selection import is_selection,project as project_selection
        if is_selection(r):
            project_selection(self.runtime,c,r,body,item['owner'])
            return
        if r['schema_version']==5 and r['kind']!='learning_stream':
            from .sync_native_history import project
            project(self.runtime,c,r,body,item['owner'],lambda sha:self._blob(group,sha))
            return
        if r['kind']=='learning_evidence_stream' and r['schema_version']==4:
            from .sync_evidence_redaction import project_continuation
            project_continuation(self.runtime,c,r,body,item['owner'])
            return
        options={'applied_at':item['applied_at']} if r['kind']=='reminder_preferences' else {}
        if r['kind']=='verification_identity' and item.get('verification_companion'):
            metadata=item['verification_companion']
            companion=dict(revision=metadata['revision'],body=parse(self._blob(group,metadata['revision']['payload']['sha256'])))
            if 'proof' in metadata:companion.update(proof=metadata['proof'],fences=self.runtime.purges.all_fences())
            elif metadata['revision']['schema_version']==5:companion['fences']=self.runtime.purges.all_fences()
            options['companion']=companion
        if r['kind']=='learning_stream':options['purge_fences']=self.runtime.purges.all_fences()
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
            changes=[]
            for member in manifest['members']:
                actor,partition,seq=position(member['position'])
                self._stream(actor,partition)
                store=self.stores[partition]
                journal=store.db.fetchone('SELECT group_id,revision_id,change_digest,change_cipher,published FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?',(actor,partition,seq))
                if (journal is None or not journal['published'] or journal['group_id']!=group
                        or journal['revision_id']!=member['revision_id'] or journal['change_digest']!=member['change_digest']):
                    fail('group_unavailable')
                proof=self._disposition(member,manifest,owners)
                if proof is not None:
                    if journal['change_cipher']:
                        fail('redaction_cleanup_required')
                    if proof.get('replacement'):
                        body=self._archived_safe(proof)
                        if body['owner_id'] not in owners:fail('owner_unauthorized')
                    elif proof['object']['kind'] in HISTORY_KINDS:
                        fail('history_replacement_required')
                    continue
                if not journal['change_cipher']:
                    fail('group_unavailable')
                ch=parse(store.cipher.open(journal['change_cipher']));r=ch['revision']
                self._member_change(ch,member,manifest)
                owner=store.db.fetchone('SELECT owner_id FROM sync_object_owner WHERE kind=? AND object_id=?',(r['kind'],r['object_id']))
                if owner is None or self.runtime.owner_mapping.get(owner[0]) not in owners:
                    fail('owner_unauthorized')
                self.runtime.check_revision(r,owner[0])
                changes.append(ch)
            return manifest,changes

    def _archived_safe(self,proof):
        revision=proof['replacement']['revision'];rid=revision_id(revision)
        if history.resolved_id(self.runtime,proof['revision_id'])!=rid:fail('history_replacement_required')
        store=self.stores[partition_for(revision['kind'])]
        row=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(revision['payload']['sha256'],))
        if row is None:fail('incomplete_payloads')
        body=parse(store.cipher.open(row[0]));history.validate(self.runtime,proof,body)
        return body

    def export_payloads(self,peer,group):
        """Current capabilities; safe bytes are separate from the manifest."""
        with self.runtime.access():
            manifest,changes=self.export_manifest(peer,group)
            live={change['revision_id'] for change in changes}
            hashes={row['sha256'] for store in self.stores.values() for row in store.db.fetchall(
                'SELECT sha256,revision_id FROM sync_payload_use WHERE group_id=? AND finalized=1',(group,)) if row['revision_id'] in live}
            payloads={item['sha256']:item for item in manifest['required_payloads'] if item['sha256'] in hashes}
            payloads.update(self._safe_payloads(manifest,self._owners(peer)))
            return list(payloads.values())

    def export_blob(self,peer,group,sha):
        with self.runtime.access():
            manifest,changes=self.export_manifest(peer,group)
            item=next((p for p in self.export_payloads(peer,group) if p['sha256']==sha),None)
            if item is None:fail('blob_unauthorized')
            live={ch['revision_id'] for ch in changes}
            live.update(revision_id(proof['replacement']['revision']) for proof in self._proofs(manifest,self._owners(peer)) if proof.get('replacement'))
            locations=[]
            for store in self.stores.values():
                rows=store.db.fetchall('SELECT u.revision_id,p.byte_length,p.codec FROM sync_payload p JOIN sync_payload_use u ON u.sha256=p.sha256 WHERE p.sha256=? AND u.group_id=? AND u.finalized=1',(sha,group))
                locations.extend((store,row) for row in rows if row['revision_id'] in live)
            if not locations:
                fail('blob_unauthorized')
            from .content_resources import ensure_capacity
            ensure_capacity(item['byte_length'])
            for store,row in locations:
                if row['byte_length']!=item['byte_length'] or row['codec']!=item['codec']:
                    fail('blob_mismatch')
                payload=store.db.fetchone('SELECT content_cipher FROM sync_payload WHERE sha256=?',(sha,))
                if payload is None:fail('incomplete_payloads')
                raw=store.cipher.open(payload[0])
                if len(raw)!=item['byte_length'] or hashlib.sha256(raw).hexdigest()!=sha:fail('blob_mismatch')
                return raw
            fail('incomplete_payloads')

    def export_group(self,peer,group):
        with self.runtime.access():
            manifest,changes=self.export_manifest(peer,group)
            return manifest,changes,{p['sha256']:self.export_blob(peer,group,p['sha256']) for p in self.export_payloads(peer,group)}
