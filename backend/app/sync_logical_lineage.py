"""Content roots for the two logical children which share large wire objects.

The host supplies verified, fixed-ID archive lookup, including any locally
verified safe-view alias. No head selection, SQL, or content search occurs here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from .sync_canonical import normalize_revision, parse, revision_id
from .sync_storage import SyncStorageError


SELECTORS = {"learning_artifact": "learning_stream", "learning_discussion_turn": "question_discussion"}


def fail(reason):
    raise SyncStorageError("sync_logical_" + reason)


def _component(kind):
    if kind in {"learning_stream", "standard_package"}:
        from . import sync_learning_stream
        return sync_learning_stream
    from .sync_receive import adapter
    return adapter(kind)


@dataclass
class _Archive:
    revision: dict
    body: dict
    component: object
    original: dict | None = None

    @property
    def source(self):
        return self.body.get("source_body", self.body)

    @property
    def identity(self):
        return self.body.get("replaces", {}).get("revision_id", revision_id(self.revision))


class _Resolver:
    def __init__(self, revision, body, lookup):
        self.lookup = lookup
        self.workspace = revision["workspace_id"]
        self.owner = body.get("owner_id")
        self.cache, self.memo, self.active = {}, {}, set()

    def checked(self, revision, body, original=None):
        try:
            revision = normalize_revision(revision)
        except (ValueError, TypeError):
            fail("revision")
        if type(body) is not dict or revision["workspace_id"] != self.workspace or body.get("owner_id") != self.owner:
            fail("owner_or_workspace")
        component = _component(revision["kind"])
        component.validate_payload(revision, body)
        result = _Archive(revision, body, component)
        if original is not None:
            if revision["schema_version"] != 3 or "replaces" not in body:
                fail("original_revision")
            try:
                original = normalize_revision(original)
            except (TypeError, ValueError):
                fail("original_revision")
            if (revision_id(original) != body["replaces"]["revision_id"] or
                    any(original[key] != revision[key] for key in ("workspace_id", "kind", "object_id")) or
                    original["schema_version"] != body["replaces"]["schema_version"] or
                    original["operation"] != "put"):
                fail("original_revision")
            result.original = original
        return result

    def load(self, identifier):
        if identifier in self.cache:
            return self.cache[identifier]
        try:
            value = self.lookup(identifier)
        except (KeyError, LookupError):
            fail("history_unavailable")
        if type(value) not in {tuple, list} or not 2 <= len(value) <= 4:
            fail("history_unavailable")
        revision, body = value[:2]
        alias = value[2] if len(value) >= 3 else None
        original = value[3] if len(value) == 4 else None
        archive = self.checked(revision, body, original)
        replaced = body.get("replaces", {}).get("revision_id") if archive.revision["schema_version"] == 3 else None
        if alias is not None and (not replaced or alias != replaced):
            fail("pin")
        if identifier not in {revision_id(archive.revision), replaced} and alias is None:
            fail("pin")
        self.cache[identifier] = archive
        return archive

    def metadata(self, archive, *, required=False):
        from .sync_snapshot_selection import is_selection,selected_archive
        if is_selection(archive.revision):
            revision,_=selected_archive(archive.revision,archive.body,self.lookup)
            return revision
        if archive.revision["schema_version"] != 3:
            return archive.revision
        if archive.original is None and required:
            loaded = self.load(revision_id(archive.revision))
            if loaded.revision != archive.revision or loaded.body != archive.body:
                fail("pin")
            archive.original = loaded.original
            if archive.original is None:
                fail("history_unavailable")
        return archive.original or archive.revision

    def parents(self, archive):
        # A safe revision's parent is the original it replaces. Following that
        # parent through its alias would invent a history cycle.
        from .sync_snapshot_selection import is_selection,selected_archive
        if is_selection(archive.revision):
            selected_archive(archive.revision,archive.body,self.lookup)
            yield self.load(archive.body['selected_revision_id'])
            return
        revision = self.metadata(archive, required=True)
        if revision['kind']=='learning_stream' and revision['schema_version']==6:
            from .sync_learning_resolution import validate_selection
            validate_selection(revision,archive.body,self.lookup)
            yield self.load(archive.body['selected_revision_id'])
            return
        parents = revision["parents"]
        if revision["kind"] == "learning_stream":
            base = archive.body["base"]
            if (base is None and parents) or (base is not None and len(parents) != 1):
                fail("history_unavailable")
        for identifier in parents:
            parent = self.load(identifier)
            if any(parent.revision[key] != revision[key] for key in ("kind", "object_id", "workspace_id")):
                fail("history_relationship")
            if revision["kind"] == "learning_stream":
                parent_body=parent.body
                if parent.revision['schema_version']==6:
                    from .sync_learning_resolution import validate_selection
                    parent_body=validate_selection(parent.revision,parent.body,self.lookup)['path'][-1][1]
                terminal = parent_body["events"][-1]
                event = terminal.get("event", terminal)
                digest = terminal.get("source_event_hash", event.get("event_hash"))
                base = archive.body["base"]
                if (event["event_id"] != base["event_id"] or
                        digest != base.get("source_event_hash", base.get("event_hash"))):
                    fail("history_relationship")
            yield parent

    def represented(self, archive, logical, identifier, seen=None):
        seen = set() if seen is None else seen
        if archive.identity in seen:
            fail("cycle")
        seen = seen | {archive.identity}
        if archive.revision["kind"] == "learning_stream":
            objects = archive.component.represented_objects(archive.body)
            # A revision-only suffix need not repeat the artifact's creation.
            if logical == "learning_artifact" and any(
                    self.artifact_id(entry.get("event", entry)) == identifier for entry in archive.body.get("events", [])):
                return True
        else:
            objects = archive.component.represented_objects(archive.revision["kind"], archive.body)
        if (logical, identifier) in objects:
            return True
        return any(self.represented(parent, logical, identifier, seen) for parent in self.parents(archive))

    def dependency(self, logical, identifier, archive, *, backing=None, container=None):
        if logical == "material_root":
            return {(logical, identifier)}
        if self.local(archive, logical, identifier):
            if container is not None and archive.revision["object_id"] != container:
                fail("selector_relationship")
            return self.roots(logical, identifier, archive)
        candidates = []
        expected = SELECTORS.get(logical)
        if logical == "learning_verification_submission":
            expected = {"verification_submission_source", "verification"}
        elif logical in {"learning_verification", "learning_verification_evaluation"}:
            expected = "verification"
        elif logical in {"material_version", "learning_task_material"}:
            expected = "material_version"
        elif logical == "message":
            expected = "ordinary_answer"
        if type(expected) is str:
            expected = {expected}
        references = [ref for ref in self.metadata(archive)["refs"]
                      if ref["role"] == "content" and (not expected or ref["kind"] in expected)]
        if logical in {"material_version", "learning_task_material", "learning_verification"}:
            references = [ref for ref in references if ref["object_id"] == identifier]
        if logical == "learning_verification_submission":
            direct = [ref for ref in references if ref["kind"] == "verification_submission_source" and ref["object_id"] == identifier]
            references = direct or [ref for ref in references if ref["kind"] == "verification"]
        if logical == "learning_discussion_turn" and container is not None:
            paired = [ref for ref in references if ref["object_id"] == container]
            if references and not paired:
                fail("selector_relationship")
            references = paired
        for ref in references:
            candidate = self.load(ref["revision_id"])
            if (ref["kind"], ref["object_id"]) != (candidate.revision["kind"], candidate.revision["object_id"]):
                fail("pin")
            if self.represented(candidate, logical, identifier):
                actual = candidate.source.get("conversation_id") if logical == "message" else candidate.revision["object_id"]
                if container is not None and actual != container:
                    fail("selector_relationship")
                candidates.append(candidate)
        if logical == "learning_verification_submission" and any(
                item.revision["kind"] == "verification_submission_source" for item in candidates):
            candidates = [item for item in candidates if item.revision["kind"] == "verification_submission_source"]
        identities = {revision_id(item.revision) for item in candidates}
        if not identities:
            fail("dependency_unavailable")
        if len(identities) != 1:
            fail("ambiguous_pin")
        return self.roots(logical, identifier, candidates[0], backing=backing)

    def local(self, archive, logical, identifier):
        if logical == "learning_discussion_turn" and archive.revision["kind"] == "question_discussion":
            return any(row["id"] == identifier for row in archive.source["turns"])
        if logical == "learning_artifact" and archive.revision["kind"] == "learning_stream":
            return any(self.artifact_id(entry.get("event", entry)) == identifier for entry in archive.body.get("events", []))
        return False

    def roots(self, logical, identifier, archive, *, backing=None):
        from .sync_snapshot_selection import is_selection,selected_archive
        if is_selection(archive.revision):
            revision,body=selected_archive(archive.revision,archive.body,self.lookup)
            return self.roots(logical,identifier,self.checked(revision,body),backing=backing)
        key = logical, identifier, revision_id(archive.revision), backing
        if key in self.active:
            fail("cycle")
        if key in self.memo:
            return set(self.memo[key])
        self.active.add(key)
        try:
            if logical in SELECTORS:
                if archive.revision["kind"] != SELECTORS[logical]:
                    fail("selector")
                result = (self.artifact(identifier, archive) if logical == "learning_artifact"
                          else self.turn(identifier, archive))
            elif logical == "learning_verification_submission" and archive.revision["kind"] in {"verification_submission_source", "verification"}:
                result = self.submission(identifier, archive, backing)
            else:
                result = {(archive.revision["kind"], archive.revision["object_id"])}
                result.update((item["kind"], item["object_id"]) for item in archive.revision["lineage"])
                # A material's immutable typed ID is authoritative even in an
                # old revision whose cached lineage omitted this direct root.
                if archive.revision["kind"] == "material_version":
                    result.add(("material_root", archive.source["material_id"]))
            self.memo[key] = result
            return set(result)
        finally:
            self.active.remove(key)

    @staticmethod
    def artifact_id(event):
        kind = event["event_type"]
        if kind in {"artifact.created", "verification.artifact_recorded", "artifact.corrected", "artifact.purged"}:
            payload = parse(event["payload_json"].encode())
            return payload["id"] if kind in {"artifact.created", "verification.artifact_recorded"} else payload["artifact_id"]

    def artifact(self, identifier, archive):
        from .core.events import event_digest
        from .sync_learning_event_codec import event_dependencies
        from . import sync_event_ext
        roots = {("learning_artifact", identifier)}
        pending, seen, created = [archive], set(), False
        while pending:
            current = pending.pop()
            if current.identity in seen:
                fail("cycle")
            seen.add(current.identity)
            for item in current.body.get("private_dispositions", []):
                if item["source_table"] == "learning_raw_artifact" and item["key"]["artifact_id"] == identifier:
                    fail("logical_content_purged")
            found_creation = False
            for entry in current.body.get("events", []):
                event = entry.get("event", entry)
                if self.artifact_id(event) != identifier:
                    continue
                kind = event["event_type"]
                if kind == "artifact.purged":
                    fail("logical_content_purged")
                found_creation |= kind in {"artifact.created", "verification.artifact_recorded"}
                payload = parse(event["payload_json"].encode())
                refs = (sync_event_ext.dependencies(kind, payload) if kind in sync_event_ext.SUPPORTED_TYPES else
                        event_dependencies(event | {"event_hash": event_digest(event)}))
                for ref in refs:
                    if ref["role"] == "content" and (ref["kind"], ref["object_id"]) != ("learning_artifact", identifier):
                        roots.update(self.dependency(ref["kind"], ref["object_id"], current, backing=identifier))
            if found_creation:
                created = True
            else:
                pending.extend(self.parents(current))
        if not created:
            fail("history_unavailable")
        return roots

    def turn(self, identifier, archive):
        from .sync_assessment import _snapshot_dependencies
        source = archive.source
        row = next((row for row in source["turns"] if row["id"] == identifier), None)
        if row is None:
            fail("selector")
        if row["status"] == "purged" or source["state"]["purged_at"] or any(
                item["source_table"] == "learning_discussion_turn" and item["key"]["id"] == identifier
                for item in archive.body.get("private_dispositions", [])):
            fail("logical_content_purged")
        roots = {("learning_discussion_turn", identifier), ("question_discussion", source["id"])}
        # Explicit history is the consumed compatible-scope path. The displayed
        # branch parent can point at an incompatible answer which was not read.
        snapshot = deepcopy(row["provider_snapshot"])
        reply = snapshot.get("reply") or {}
        if "history_turn_ids" in reply:
            reply.pop("parent_turn_id", None)
            reply.pop("requested_parent", None)
        origin = snapshot.get("branch_origin")
        if origin:
            # The branch leaf describes the fork. The per-copy source names
            # the actual text in this row, which may precede that leaf.
            field = "turn_id" if "discussion_id" in origin else "message_id"
            origin[field] = origin["source_" + field]
        # Teaching records name this turn as their subject. Remove only those
        # subject IDs; explicit self references elsewhere remain cycle errors.
        def subject(value):
            if type(value) is dict:
                for key in ("answer_id", "message_id"):
                    if value.get(key) == identifier:
                        value[key] = None
                for child in value.values():
                    subject(child)
            elif type(value) is list:
                for child in value:
                    subject(child)
        subject(snapshot.get("teaching"))
        refs = set(_snapshot_dependencies(snapshot))
        containers = {}
        def bind(kind, value, container):
            if value and container:
                key = kind, value
                if key in containers and containers[key] != container:
                    fail("selector_relationship")
                containers[key] = container
        if origin:
            if "discussion_id" in origin:
                bind("learning_discussion_turn", origin["source_turn_id"], origin["discussion_id"])
                for value in reply.get("history_turn_ids", []):
                    if not self.local(archive, "learning_discussion_turn", value):
                        bind("learning_discussion_turn", value, origin["discussion_id"])
            else:
                bind("message", origin["source_message_id"], origin["conversation_id"])
        merge = snapshot.get("branch_merge") or {}
        for parent in merge.get("parents", []):
            bind("learning_discussion_turn", parent["source_id"], parent["id"])
        for item in merge.get("references", []):
            parents = merge["parents"]
            if len(parents) != 2:
                fail("selector_relationship")
            bind("learning_discussion_turn", item["id"], parents[0 if item["side"] == "left" else 1]["id"])
        for run in snapshot.get("python_runs", []):
            item = run["origin"]
            bind("learning_discussion_turn" if item["kind"] == "discussion" else "message", item["answer_id"], item["id"])
        def origins(value):
            if type(value) is dict:
                item = value.get("origin")
                if item:
                    for field in ("answer_id", "message_id"):
                        bind("learning_discussion_turn" if item["kind"] == "discussion" else "message", item[field], item["scope_id"])
                for key, child in value.items():
                    if key != "origin":
                        origins(child)
            elif type(value) is list:
                for child in value:
                    origins(child)
        origins(snapshot.get("teaching"))
        for item in row["sources"]:
            if item["kind"] == "discussion":
                refs.add(("learning_discussion_turn", item["turn_id"], "content"))
                bind("learning_discussion_turn", item["turn_id"], item["discussion_id"])
            else:
                refs.add(("message", item["message_id"], "content"))
                bind("message", item["message_id"], item["conversation_id"])
        state = source["state"]
        for field, kind in (("verification_id", "learning_verification"), ("submission_id", "learning_verification_submission"),
                            ("evaluation_id", "learning_verification_evaluation")):
            if state[field]:
                refs.add((kind, state[field], "content"))
        # Every container edge produced by the typed snapshot walker has an
        # exact answer/turn alongside it. It is organization, never permission
        # to inherit all of that container's other answers.
        for kind, value, role in sorted(refs):
            if role == "content" and kind not in {"conversation", "learning_question_discussion"}:
                roots.update(self.dependency(kind, value, archive, container=containers.get((kind, value))))
        return roots

    def submission(self, identifier, archive, backing):
        source = (archive.source if archive.revision["kind"] == "verification_submission_source" else
                  next((row for row in archive.source["submissions"] if row["id"] == identifier), None))
        if source is None or identifier != source["id"]:
            fail("selector")
        if any(item["source_table"] == "learning_verification_submission" and item["key"]["id"] == identifier
               for item in archive.body.get("private_dispositions", [])):
            fail("logical_content_purged")
        roots = {("learning_verification_submission", identifier)}
        if archive.revision["kind"] == "verification_submission_source":
            roots.add(("verification_submission_source", identifier))
        if backing is not None and source["artifact_id"] != backing:
            fail("artifact_relationship")
        if source["artifact_id"]:
            # The canonical input and its raw artifact contain the same input.
            # That backing ID is a root, not a second content read or a pin to
            # a later action head. Help records below supply its actual inputs.
            roots.add(("learning_artifact", source["artifact_id"]))
        for record in source["content"].get("help_context", {}).get("records", []):
            kind, value = (("learning_verification_evaluation", record["evaluation_id"]) if record["kind"] == "reference_answer"
                           else ("learning_discussion_turn", record["turn_id"]))
            roots.update(self.dependency(kind, value, archive,
                container=record.get("discussion_id") if record["kind"] == "discussion_reply" else None))
        return roots


def scoped_roots(logical_kind, logical_id, revision, body, lookup):
    """Return exact child roots, or None only for an unimplemented selector.

    lookup(rid) returns (revision, body[, trusted_alias_source_id[, original]]).
    The optional metadata belongs to the host's verified archive/proof, never
    the wire body. Missing fixed history is an error, not aggregate fallback.
    """
    from .sync_snapshot_selection import is_selection,selected_archive
    if is_selection(revision):
        revision,body=selected_archive(revision,body,lookup)
        roots=scoped_roots(logical_kind,logical_id,revision,body,lookup)
        return {(item['kind'],item['object_id']) for item in revision['lineage']} if roots is None else roots
    if logical_kind not in SELECTORS:
        return None
    if type(logical_id) is not str or not logical_id.strip():
        fail("selector")
    try:
        revision = normalize_revision(revision)
    except (TypeError, ValueError):
        fail("revision")
    if type(body) is not dict:
        fail("payload")
    resolver = _Resolver(revision, body, lookup)
    archive = resolver.checked(revision, body)
    return resolver.roots(logical_kind, logical_id, archive)
