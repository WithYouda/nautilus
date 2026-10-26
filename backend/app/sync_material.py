"""Typed immutable materials, explicit memberships and terminal OCR history.

The host validates main-store conversation/run ownership, selects revisions and
coordinates permanent fences. Raw originals use verified content-addressed
blobs. SQL projection never performs OCR, rendering, fetching or file access.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import PurePosixPath, PureWindowsPath

from .content_resources import ensure_capacity
from .providers import ProviderError
from .sync_assessment import _array, _b, _enum, _i, _id, _nullable, _row, _rows, _s, _shape
from .sync_canonical import encode, normalize_revision, parse
from .sync_snapshot import SyncSnapshotError, export_material_provenance, export_source_url
from .sync_storage import SyncStorageError


KINDS = frozenset({"material_version", "material_membership", "material_ocr"})
PARTITION = "learning"
NS = _nullable(_s)
_SCOPE = _enum("conversation", "discussion")
_VERSION_FIELDS = {"id", "material_id", "owner_id", "scope_kind", "scope_id", "version", "title", "content", "url", "content_kind", "provenance_json", "created_at", "purged_at"}
_ORIGINAL_FIELDS = {"version_id", "filename", "media_type", "content", "sha256", "purged_at"}
_LIBRARY_FIELDS = {"owner_id", "material_id", "created_at", "removed_at"}
_LINK_FIELDS = {"owner_id", "scope_kind", "scope_id", "version_id", "created_at"}
_OCR_FIELDS = {"id", "owner_id", "scope_kind", "scope_id", "source_version_id", "status", "pages_json", "model_json", "error_code", "result_version_id", "created_at", "updated_at", "purged_at"}
_MODEL_LOCAL = {"provider_profile_id", "provider_model_id", "provider_config_version"}


def _fail(code="invalid_payload"):
    raise SyncStorageError("sync_material_" + code)


def _positive(value):
    if _i(value) < 1:
        _fail()
    return value


def _sha(value):
    if len(_s(value)) != 64 or any(char not in "0123456789abcdef" for char in value):
        _fail("digest")
    return value


def _filename(value):
    if value is None:
        return None
    _s(value)
    if not value or value in {".", ".."} or PurePosixPath(value).name != value or PureWindowsPath(value).name != value or PureWindowsPath(value).drive or any(ord(char) < 32 for char in value):
        _fail("filename")
    return value


def _json(value):
    return parse(_s(value).encode("utf-8"))


def _schema(c, table, fields):
    if {row[1] for row in c.execute(f"PRAGMA table_info({table})")} != fields:
        _fail("unclassified_columns")


def _capacity(size):
    try:
        ensure_capacity(size)
    except ProviderError:
        _fail("resource_limit")


_PAGE = _shape({"number": _positive, "text": _s, "status": _enum("pending", "recognized", "empty", "failed"),
    "error_code": NS, "reviewed": _b}, optional={"status", "error_code", "reviewed"})
_MODEL = _shape({"model": _s, "protocol": _s, "capability_source": _s,
    "provider_profile_id": NS, "provider_model_id": NS, "provider_config_version": _nullable(_i)},
    optional={"provider_profile_id", "provider_model_id", "provider_config_version"})


def _model(value):
    if value is None:
        return None
    _MODEL(value)
    return {key: item for key, item in value.items() if key not in _MODEL_LOCAL}


def _provenance(value):
    try:
        result = export_material_provenance(value)
    except SyncSnapshotError:
        _fail("provenance")
    if result.get("kind") == "obsidian_local":
        result.pop("connection_id", None)
        _sha(result["sha256"])
        if result.get("retrieval_scope") is not None:
            _shape({"kind": _SCOPE, "id": _id})(result["retrieval_scope"])
    if result.get("kind") == "web":
        _id(result["run_id"])
        _i(result["item_index"])
    if result.get("kind") in {"file", "ocr_text"}:
        _enum("text", "image", "pdf")(result["input_kind"])
        _enum("text", "image")(result["input_mode"])
        _array(_PAGE)(result.get("pages", []))
    if result.get("kind") == "ocr_text":
        _id(result["source_version_id"])
        _id(result["ocr_job_id"])
        result["model"] = _model(result["model"])
    return result


_ORIGINAL = _shape({"version_id": _id, "filename": _filename, "media_type": NS,
    "sha256": _sha, "byte_length": _i, "codec": _enum("raw")})
_VERSION = {"id": _id, "owner_id": _id, "material_id": _id, "scope_kind": _SCOPE, "scope_id": _id,
    "version": _positive, "title": _s, "content": NS, "url": export_source_url,
    "content_kind": _enum("text", "excerpt", "page"), "provenance": _provenance, "created_at": _s,
    "original": _nullable(_ORIGINAL)}
_LINK = _shape({"scope_kind": _SCOPE, "scope_id": _id, "version_id": _id, "created_at": _s})
_NATIVE_VERSION = _shape({"version_id": _id, "scope_kind": _SCOPE, "scope_id": _id})
_MEMBERSHIP = {"id": _id, "owner_id": _id, "in_library": _b, "library_created_at": NS,
    "library_removed_at": NS, "native_versions": _array(_NATIVE_VERSION), "links": _array(_LINK)}
_OCR = {"id": _id, "owner_id": _id, "scope_kind": _SCOPE, "scope_id": _id, "source_version_id": _id,
    "status": _enum("review", "failed", "canceled", "confirmed"), "pages": _array(_PAGE), "model": _model,
    "error_code": NS, "result_version_id": NS, "created_at": _s, "updated_at": _s}


def _validate(kind, body):
    if kind not in KINDS:
        _fail("unsupported")
    fields={"material_version": _VERSION, "material_membership": _MEMBERSHIP, "material_ocr": _OCR}[kind]
    _shape(fields | ({'cleared_versions':_array(_id)} if kind=='material_membership' else {}),
        optional={'cleared_versions'} if kind=='material_membership' else set())(body)
    if kind == "material_version":
        provenance = body["provenance"]
        if _provenance(provenance) != provenance:
            _fail("private_provenance")
        if body["original"] is not None and body["original"]["version_id"] != body["id"]:
            _fail("object_identity")
        if provenance.get("kind") == "file" and body["original"] is None:
            _fail("original_missing")
        if provenance.get("kind") == "obsidian_local" and body["original"] is not None and provenance["sha256"] != body["original"]["sha256"]:
            _fail("original_digest")
        if body["content"] is None and not (provenance.get("kind") == "file" and provenance.get("input_mode") == "image" and body["original"] is not None):
            _fail("content_missing")
        if provenance.get("kind") == "ocr_text" and (body["original"] is not None or provenance["source_version_id"] == body["id"]):
            _fail("source_identity")
    elif kind == "material_membership":
        if body["in_library"] != (body["library_created_at"] is not None) or not body["in_library"] and body["library_removed_at"] is not None:
            _fail("membership")
        keys = [(row["scope_kind"], row["scope_id"], row["version_id"]) for row in body["links"]]
        if keys != sorted(set(keys)):
            _fail("membership")
        versions = [row["version_id"] for row in body["native_versions"]]
        if not versions or versions != sorted(set(versions)) or any(link["version_id"] not in versions for link in body["links"]):
            _fail("membership")
        if 'cleared_versions' in body and body['cleared_versions']!=versions:
            _fail('cleared_membership_scope')
    else:
        if _model(body["model"]) != body["model"]:
            _fail("private_model")
        if (body["status"] == "confirmed") != (body["result_version_id"] is not None):
            _fail("result_identity")
        numbers = [page["number"] for page in body["pages"]]
        if numbers != sorted(set(numbers)):
            _fail("pages")


def validate_payload(revision, body):
    if revision['schema_version']==5:
        from .sync_baseline_material import validate_payload as validate_native
        return validate_native(revision,body)
    try:
        revision = normalize_revision(revision)
        if revision["schema_version"] != 1 or revision["operation"] not in {"put", "resolve"}:
            _fail("unsupported")
        _validate(revision["kind"], body)
        if revision["object_id"] != body["id"]:
            _fail("object_identity")
        raw = encode(body)
        if revision["payload"] != dict(sha256=hashlib.sha256(raw).hexdigest(), byte_length=len(raw), codec="json"):
            _fail("payload_digest")
    except SyncStorageError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        _fail()


def required_blobs(revision, body):
    validate_payload(revision, body)
    if revision['schema_version']==5:return []
    original = body.get("original")
    return [] if original is None else [{key: original[key] for key in ("sha256", "byte_length", "codec")}]


def payload_schema(body):
    if body.get('material_schema')==5:
        from .sync_baseline_material import validate_body
        validate_body(body)
        return 5
    return 1


def _mapping(c, owner, workspace_owner=None):
    row = c.execute("SELECT workspace_owner FROM sync_owner_map WHERE local_owner=?", (owner,)).fetchone()
    if row is None or workspace_owner is not None and row[0] != workspace_owner:
        _fail("owner_mismatch")


def _root(c, material_id, owner, *, allow_cleared=False):
    rows = _rows(c, "SELECT id,owner_id,purged_at FROM learning_task_material WHERE material_id=?", (material_id,))
    if not rows:
        _fail("root_missing")
    if any(row["owner_id"] != owner for row in rows):
        _fail("owner_mismatch")
    if not allow_cleared and any(row["purged_at"] for row in rows):
        _fail("purged_content")


def _owned_version(c, identifier, owner, *, allow_cleared=False):
    row = _row(c, "SELECT * FROM learning_task_material WHERE id=?", (identifier,))
    if row is None:
        _fail("dependency_missing")
    if row["owner_id"] != owner:
        _fail("owner_mismatch")
    if row["purged_at"] and not allow_cleared:
        _fail("purged_content")
    return row


def _scope(c, kind, identifier, owner):
    if kind == "discussion":
        row = _row(c, "SELECT owner_id FROM learning_question_discussion WHERE id=?", (identifier,))
        if row is None:
            _fail("scope_missing")
        if row["owner_id"] != owner:
            _fail("owner_mismatch")
    # Conversation ownership lives in the separate main DB. The host resolves
    # the explicit organization ref before calling this learning projection.


def snapshot(c, kind, object_id, workspace_owner):
    if kind == "material_version":
        _schema(c, "learning_task_material", _VERSION_FIELDS)
        _schema(c, "learning_material_original", _ORIGINAL_FIELDS)
        row = _row(c, "SELECT id,owner_id,material_id,scope_kind,scope_id,version,title,content,url,content_kind,provenance_json,created_at,purged_at FROM learning_task_material WHERE id=?", (object_id,))
        if row is None:
            return None
        _mapping(c, row["owner_id"], workspace_owner)
        _root(c, row["material_id"], row["owner_id"])
        _scope(c, row["scope_kind"], row["scope_id"], row["owner_id"])
        body = {key: row[key] for key in _VERSION if key not in {"owner_id", "original", "provenance"}}
        body.update(owner_id=workspace_owner, provenance=_provenance(_json(row["provenance_json"])), original=None)
        original = _row(c, "SELECT version_id,filename,media_type,sha256,length(content) AS byte_length,purged_at FROM learning_material_original WHERE version_id=?", (object_id,))
        if original:
            if original["purged_at"] or original["byte_length"] is None:
                _fail("purged_content")
            body["original"] = {key: value for key, value in original.items() if key != "purged_at"} | dict(codec="raw")
    elif kind == "material_membership":
        _schema(c, "learning_task_material", _VERSION_FIELDS)
        _schema(c, "learning_material_library", _LIBRARY_FIELDS)
        _schema(c, "learning_material_link", _LINK_FIELDS)
        source = _row(c, "SELECT owner_id FROM learning_task_material WHERE material_id=? ORDER BY version LIMIT 1", (object_id,))
        if source is None:
            return None
        owner = source["owner_id"]
        _mapping(c, owner, workspace_owner)
        _root(c, object_id, owner, allow_cleared=True)
        library = _row(c, "SELECT created_at,removed_at FROM learning_material_library WHERE owner_id=? AND material_id=?", (owner, object_id))
        links = _rows(c, "SELECT l.scope_kind,l.scope_id,l.version_id,l.created_at FROM learning_material_link l JOIN learning_task_material m ON m.id=l.version_id WHERE m.material_id=? AND l.owner_id=? ORDER BY l.scope_kind,l.scope_id,l.version_id", (object_id, owner))
        body = dict(id=object_id, owner_id=workspace_owner, in_library=library is not None,
            library_created_at=library["created_at"] if library else None, library_removed_at=library["removed_at"] if library else None,
            native_versions=_rows(c, "SELECT id AS version_id,scope_kind,scope_id FROM learning_task_material WHERE owner_id=? AND material_id=? ORDER BY id", (owner, object_id)), links=links)
        cleared=[row[0] for row in c.execute('SELECT id FROM learning_task_material WHERE owner_id=? AND material_id=? AND purged_at IS NOT NULL ORDER BY id',(owner,object_id))]
        if cleared:body['cleared_versions']=cleared
        for link in links:
            _scope(c, link["scope_kind"], link["scope_id"], owner)
    elif kind == "material_ocr":
        _schema(c, "learning_material_ocr", _OCR_FIELDS)
        row = _row(c, "SELECT id,owner_id,scope_kind,scope_id,source_version_id,status,pages_json,model_json,error_code,result_version_id,created_at,updated_at,purged_at FROM learning_material_ocr WHERE id=?", (object_id,))
        if row is None:
            return None
        _mapping(c, row["owner_id"], workspace_owner)
        if row["purged_at"] or row["status"] == "purged":
            _fail("purged_content")
        if row["status"] == "running":
            return None
        source = _owned_version(c, row["source_version_id"], row["owner_id"])
        _root(c, source["material_id"], row["owner_id"])
        body = {key: row[key] for key in _OCR if key not in {"owner_id", "pages", "model"}}
        body.update(owner_id=workspace_owner, pages=_json(row["pages_json"]), model=_model(_json(row["model_json"])) if row["model_json"] is not None else None)
        _ocr_source(c, body, row["owner_id"])
    else:
        _fail("unsupported")
    _validate(kind, body)
    encode(body)
    return body


def source_blobs(c, kind, object_id):
    if kind not in KINDS:
        _fail("unsupported")
    if kind != "material_version":
        return {}
    _schema(c, "learning_material_original", _ORIGINAL_FIELDS)
    _schema(c, "learning_task_material", _VERSION_FIELDS)
    row = _row(c, "SELECT m.owner_id,m.material_id,m.purged_at AS material_purged,o.purged_at,o.sha256,length(o.content) AS byte_length FROM learning_task_material m JOIN learning_material_original o ON o.version_id=m.id WHERE m.id=?", (object_id,))
    if row is None:
        return {}
    _mapping(c, row["owner_id"])
    _root(c, row["material_id"], row["owner_id"])
    if row["material_purged"] or row["purged_at"] or row["byte_length"] is None:
        _fail("purged_content")
    _sha(row["sha256"])
    _capacity(row["byte_length"])
    raw = c.execute("SELECT content FROM learning_material_original WHERE version_id=?", (object_id,)).fetchone()[0]
    if type(raw) is not bytes or len(raw) != row["byte_length"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        _fail("original_digest")
    return {row["sha256"]: raw}


def represented_objects(kind, body):
    if body.get('material_schema')==5:
        from .sync_baseline_material import represented_objects as native_objects
        return native_objects(kind,body)
    _validate(kind, body)
    result = {(kind, body["id"])}
    if kind == "material_version":
        result.add(("learning_task_material", body["id"]))
    elif kind == "material_membership":
        result.add(("material_root", body["id"]))
    else:
        result.add(("learning_material_ocr", body["id"]))
    return result


def lineage(kind, body):
    """Direct purge roots; the host additionally inherits content-ref lineage."""
    if body.get('material_schema')==5:return []
    _validate(kind, body)
    if kind == "material_version":
        return [("material_root", body["material_id"])]
    if kind == "material_membership":
        return [] if body.get('cleared_versions') else [("material_root",body['id'])]
    return []  # The source_version_id content ref carries its material root.


def dependencies(kind, body):
    if body.get('material_schema')==5:
        from .sync_baseline_material import dependencies as native_dependencies
        return native_dependencies(kind,body)
    _validate(kind, body)
    refs = set()
    def scope(kind, identifier):
        refs.add(("conversation" if kind == "conversation" else "learning_question_discussion", identifier, "organization"))
    if kind == "material_membership":
        for link in body["links"] + body["native_versions"]:
            scope(link["scope_kind"], link["scope_id"])
            refs.add(("material_version", link["version_id"], "organization" if link['version_id'] in body.get('cleared_versions',[]) else "content"))
    else:
        scope(body["scope_kind"], body["scope_id"])
        if kind == "material_ocr":
            refs.add(("material_version", body["source_version_id"], "content"))
            if body["result_version_id"]:
                refs.add(("material_version", body["result_version_id"], "content"))
        else:
            provenance = body["provenance"]
            if provenance.get("kind") == "web":
                refs.add(("ordinary_answer" if body["scope_kind"] == "conversation" else "learning_discussion_turn", provenance["run_id"], "content"))
            if provenance.get("source_version_id"):
                refs.add(("material_version", provenance["source_version_id"], "content"))
            retrieval = provenance.get("retrieval_scope")
            if retrieval:
                scope(retrieval["kind"], retrieval["id"])
    return sorted(refs)


def _original(c, descriptor, read_blob):
    if descriptor is None:
        return None
    _capacity(descriptor["byte_length"])
    raw = read_blob(descriptor["sha256"])
    if type(raw) is not bytes or len(raw) != descriptor["byte_length"] or hashlib.sha256(raw).hexdigest() != descriptor["sha256"]:
        _fail("original_digest")
    return raw


def _ocr_source(c, body, owner):
    source = _owned_version(c, body["source_version_id"], owner)
    source_provenance = _provenance(_json(source["provenance_json"]))
    if source_provenance.get("kind") != "file" or source_provenance.get("input_kind") not in {"image", "pdf"}:
        _fail("ocr_source")
    original = _row(c, "SELECT content IS NOT NULL AS available,purged_at FROM learning_material_original WHERE version_id=?", (source["id"],))
    if original is None or original["purged_at"] or not original["available"]:
        _fail("source_unavailable")
    if [page["number"] for page in body["pages"]] != [page["number"] for page in source_provenance["pages"]]:
        _fail("pages")
    if body["result_version_id"]:
        result = _owned_version(c, body["result_version_id"], owner)
        provenance = _provenance(_json(result["provenance_json"]))
        if result["material_id"] != source["material_id"] or provenance.get("kind") != "ocr_text" or provenance.get("source_version_id") != source["id"] or provenance.get("ocr_job_id") != body["id"] or provenance.get("pages") != body["pages"] or provenance.get("model") != body["model"]:
            _fail("result_identity")
    return source


def _project_version(c, body, owner, read_blob):
    source = body["provenance"].get("source_version_id")
    if source and _owned_version(c, source, owner)["material_id"] != body["material_id"]:
        _fail("source_identity")
    if body["provenance"].get("kind") == "web" and body["scope_kind"] == "discussion":
        turn = _row(c, "SELECT d.owner_id,t.discussion_id,t.status FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id WHERE t.id=?", (body["provenance"]["run_id"],))
        if turn is None or turn["owner_id"] != owner or turn["discussion_id"] != body["scope_id"] or turn["status"] not in {"succeeded", "failed"}:
            _fail("source_identity")
    raw = _original(c, body["original"], read_blob)
    existing = _row(c, "SELECT * FROM learning_task_material WHERE id=?", (body["id"],))
    previous = _row(c, "SELECT version_id,filename,media_type,sha256,length(content) AS byte_length,purged_at FROM learning_material_original WHERE version_id=?", (body["id"],))
    if existing:
        if existing["owner_id"] != owner:
            _fail("owner_mismatch")
        if existing["purged_at"] or previous and previous["purged_at"]:
            _fail("purged_content")
        if any(existing[key] != body[key] for key in _VERSION if key not in {"owner_id", "provenance", "original"}) or _provenance(_json(existing["provenance_json"])) != body["provenance"]:
            _fail("immutable_content")
        if (previous is None) != (body["original"] is None):
            _fail("immutable_content")
        if previous:
            descriptor = body["original"]
            if any(previous[key] != descriptor[key] for key in previous if key != "purged_at"):
                _fail("immutable_content")
            stored = c.execute("SELECT content FROM learning_material_original WHERE version_id=?", (body["id"],)).fetchone()[0]
            if stored != raw:
                _fail("immutable_content")
        return
    collision = c.execute("SELECT 1 FROM learning_task_material WHERE owner_id=? AND material_id=? AND version=?", (owner, body["material_id"], body["version"])).fetchone()
    if collision:
        _fail("version_collision")
    values = {key: value for key, value in body.items() if key not in {"owner_id", "provenance", "original"}}
    values.update(owner_id=owner, provenance_json=encode(body["provenance"]).decode(), purged_at=None)
    c.execute(f"INSERT INTO learning_task_material ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))
    if body["original"]:
        original = body["original"]
        c.execute("INSERT INTO learning_material_original(version_id,filename,media_type,content,sha256,purged_at) VALUES (?,?,?,?,?,NULL)", (body["id"], original["filename"], original["media_type"], raw, original["sha256"]))


def _project_membership(c, body, owner):
    cleared=set(body.get('cleared_versions',[]))
    _root(c, body["id"], owner, allow_cleared=bool(cleared))
    for native in body["native_versions"]:
        row = _owned_version(c, native["version_id"], owner, allow_cleared=native['version_id'] in cleared)
        if bool(row['purged_at'])!=(native['version_id'] in cleared):_fail('cleared_membership_scope')
        if row["material_id"] != body["id"] or (row["scope_kind"], row["scope_id"]) != (native["scope_kind"], native["scope_id"]):
            _fail("membership")
        _scope(c, native["scope_kind"], native["scope_id"], owner)
    for link in body["links"]:
        if _owned_version(c, link["version_id"], owner, allow_cleared=link['version_id'] in cleared)["material_id"] != body["id"]:
            _fail("membership")
        _scope(c, link["scope_kind"], link["scope_id"], owner)
    if body["in_library"]:
        c.execute("INSERT INTO learning_material_library(owner_id,material_id,created_at,removed_at) VALUES (?,?,?,?) ON CONFLICT(owner_id,material_id) DO UPDATE SET created_at=excluded.created_at,removed_at=excluded.removed_at", (owner, body["id"], body["library_created_at"], body["library_removed_at"]))
    else:
        c.execute("DELETE FROM learning_material_library WHERE owner_id=? AND material_id=?", (owner, body["id"]))
    c.execute("DELETE FROM learning_material_link WHERE owner_id=? AND version_id IN (SELECT id FROM learning_task_material WHERE owner_id=? AND material_id=?)", (owner, owner, body["id"]))
    c.executemany("INSERT INTO learning_material_link(owner_id,scope_kind,scope_id,version_id,created_at) VALUES (?,?,?,?,?)", [(owner, link["scope_kind"], link["scope_id"], link["version_id"], link["created_at"]) for link in body["links"]])


def _project_ocr(c, body, owner):
    _ocr_source(c, body, owner)
    existing = _row(c, "SELECT * FROM learning_material_ocr WHERE id=?", (body["id"],))
    values = {key: value for key, value in body.items() if key not in {"owner_id", "pages", "model"}}
    values.update(owner_id=owner, pages_json=encode(body["pages"]).decode(), model_json=encode(body["model"]).decode() if body["model"] is not None else None, purged_at=None)
    if existing:
        if existing["owner_id"] != owner:
            _fail("owner_mismatch")
        if existing["purged_at"] or existing["status"] == "purged":
            _fail("purged_content")
        if any(existing[key] != values[key] for key in ("scope_kind", "scope_id", "source_version_id", "created_at")) or (_model(_json(existing["model_json"])) if existing["model_json"] is not None else None) != body["model"]:
            _fail("immutable_content")
        changes = {key: values[key] for key in ("status", "pages_json", "error_code", "result_version_id", "updated_at")}
        c.execute(f"UPDATE learning_material_ocr SET {','.join(key+'=?' for key in changes)} WHERE id=?", (*changes.values(), body["id"]))
    else:
        c.execute(f"INSERT INTO learning_material_ocr ({','.join(values)}) VALUES ({','.join('?' for _ in values)})", tuple(values.values()))


def project(c, revision, body, local_owner, read_blob):
    validate_payload(revision, body)
    if not c.in_transaction:
        _fail("transaction_required")
    if c.execute("SELECT 1 FROM local_identity WHERE id=?", (local_owner,)).fetchone() is None:
        _fail("local_owner_missing")
    _mapping(c, local_owner, body["owner_id"])
    try:
        kind = revision["kind"]
        if kind != "material_membership":
            _scope(c, body["scope_kind"], body["scope_id"], local_owner)
        root = body.get("material_id")
        if root and c.execute("SELECT 1 FROM learning_task_material WHERE material_id=?", (root,)).fetchone():
            _root(c, root, local_owner)
        if kind == "material_version":
            _project_version(c, body, local_owner, read_blob)
        elif kind == "material_membership":
            _project_membership(c, body, local_owner)
        else:
            _project_ocr(c, body, local_owner)
    except SyncStorageError:
        raise
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        _fail("projection_failed")
