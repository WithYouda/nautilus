"""Native archives of retained material/OCR tombstones, never prior content."""
import hashlib

from . import sync_material as material
from .sync_canonical import encode, normalize_revision, parse
from .sync_event_ext import _instant
from .sync_history_redaction import _fences
from .sync_storage import SyncStorageError


KINDS = {"material_version", "material_ocr"}
PARTITION = "learning"
SCHEMA_VERSION = 5
FIELDS = {"owner_id", "id", "material_schema", "source_kind", "source_body", "baseline_fences", "private_dispositions"}
VERSION = {"id", "owner_id", "material_id", "scope_kind", "scope_id", "version", "title", "content", "url", "content_kind", "provenance", "created_at", "purged_at", "original"}
OCR = {"id", "owner_id", "scope_kind", "scope_id", "source_version_id", "status", "pages", "model", "error_code", "result_version_id", "created_at", "updated_at", "purged_at"}
UNAVAILABLE = {"learning_task_material": ["content", "provenance", "title", "url"],
    "learning_material_original": ["byte_length", "content", "filename", "media_type", "sha256"],
    "learning_material_ocr": ["error_code", "model", "pages", "status", "updated_at"]}


def fail(reason):
    raise SyncStorageError("sync_baseline_material_" + reason)


def exact(value, fields):
    if type(value) is not dict or set(value) != fields:
        fail("fields")


def validate_body(body):
    exact(body, FIELDS)
    if type(body["material_schema"]) is not int or body["material_schema"] != 5 or body["source_kind"] not in KINDS:
        fail("schema")
    source, kind = body["source_body"], body["source_kind"]
    exact(source, VERSION if kind == "material_version" else OCR)
    for field in ("id", "owner_id"):
        material._id(body[field])
        if body[field] != source[field]:
            fail("identity")
    material._id(source["scope_id"])
    if source["scope_kind"] not in {"conversation", "discussion"}:
        fail("scope")
    _instant(source["created_at"]); _instant(source["purged_at"])
    expected = {("learning_task_material" if kind == "material_version" else "learning_material_ocr", source["id"]): source["purged_at"]}
    if kind == "material_version":
        material._id(source["material_id"]); material._positive(source["version"])
        if source["content_kind"] not in {"text", "excerpt", "page"} or any(source[key] is not None for key in ("title", "content", "url")) or source["provenance"] != {}:
            fail("residual_body")
        if source["original"] is not None:
            exact(source["original"], {"version_id", "purged_at"})
            if source["original"]["version_id"] != source["id"]:
                fail("original_identity")
            _instant(source["original"]["purged_at"])
            expected["learning_material_original", source["id"]] = source["original"]["purged_at"]
    else:
        material._id(source["source_version_id"])
        material._nullable(material._id)(source["result_version_id"])
        _instant(source["updated_at"])
        if source["status"] != "purged" or source["pages"] != [] or source["model"] is not None or source["error_code"] is not None or source["updated_at"] != source["purged_at"]:
            fail("residual_body")
    ids = body["baseline_fences"]
    if type(ids) is not list or not ids or ids != sorted(set(ids)):
        fail("fences")
    for identifier in ids:
        material._id(identifier)
    seen, used = set(), set()
    if type(body["private_dispositions"]) is not list:
        fail("dispositions")
    for item in body["private_dispositions"]:
        exact(item, {"source_table", "key", "purged_at", "purge_id", "lineage_path", "unavailable_fields"})
        table = item["source_table"]
        if table not in UNAVAILABLE:
            fail("table")
        exact(item["key"], {"version_id" if table == "learning_material_original" else "id"})
        identifier = next(iter(item["key"].values()))
        key = table, identifier
        if key not in expected or key in seen or item["purged_at"] != expected[key] or item["unavailable_fields"] != UNAVAILABLE[table]:
            fail("disposition")
        path = item["lineage_path"]
        end = dict(kind=table, object_id=identifier)
        if type(path) is not list or len(path) != 2 or path[-1] != end:
            fail("path")
        root = path[0]
        exact(root, {"kind", "object_id"}); material._id(root["object_id"])
        if kind == "material_version":
            valid = root in [dict(kind="material_root", object_id=source["material_id"]), dict(kind="material_version", object_id=source["id"])]
        else:
            valid = root["kind"] == "material_root"  # source-version binding is checked on both SQL sides.
        if not valid:
            fail("root")
        material._id(item["purge_id"])
        seen.add(key); used.add(item["purge_id"])
    if seen != set(expected) or used != set(ids):
        fail("disposition_coverage")


def validate_payload(revision, body):
    if body.get("native_history") is True:
        from . import sync_native_redaction
        return sync_native_redaction.validate_payload(revision, body)
    revision = normalize_revision(revision)
    validate_body(body)
    if revision["schema_version"] != 5 or revision["kind"] != body["source_kind"] or revision["object_id"] != body["id"] or revision["operation"] != "put" or len(revision["parents"]) > 1:
        fail("revision")
    raw = encode(body)
    if revision["payload"] != dict(codec="json", byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest()):
        fail("digest")


def validate_fences(revision, body, fences):
    validate_payload(revision, body)
    from . import sync_native_redaction
    body = sync_native_redaction.inner(body)
    known = _fences(list(fences.values()) if type(fences) is dict else fences, revision["workspace_id"])
    for item in body["private_dispositions"]:
        if item["purge_id"] not in known or item["lineage_path"][0] not in known[item["purge_id"]]["target_roots"]:
            fail("fence_required")
    if any(root in revision["lineage"] for fence in known.values() for root in fence["target_roots"]):
        fail("residual_lineage_fenced")
    return revision, body


def required_blobs(revision, body):
    validate_payload(revision, body)
    return []


def represented_objects(kind, body):
    validate_body(body)
    if kind != body["source_kind"]:
        fail("kind")
    return {(kind, body["id"]), ("learning_task_material" if kind == "material_version" else "learning_material_ocr", body["id"])}


def dependencies(kind, body):
    validate_body(body)
    if kind != body["source_kind"]:
        fail("kind")
    source = body["source_body"]
    refs = {("conversation" if source["scope_kind"] == "conversation" else "learning_question_discussion", source["scope_id"], "organization")}
    if kind == "material_ocr":
        refs.add(("material_version", source["source_version_id"], "organization"))
        if source["result_version_id"]:
            refs.add(("material_version", source["result_version_id"], "organization"))
    return sorted(refs)


def build(runtime, c, owner, kind, identifier):
    if kind not in KINDS or owner not in runtime.owner_mapping:
        fail("owner_or_kind")
    table = "learning_task_material" if kind == "material_version" else "learning_material_ocr"
    material._schema(c, table, material._VERSION_FIELDS if kind == "material_version" else material._OCR_FIELDS)
    row = material._row(c, "SELECT * FROM " + table + " WHERE id=?", (identifier,))
    if row is None:
        return None
    if row["owner_id"] != owner:
        fail("owner")
    if row["purged_at"] is None:
        return None
    portable = runtime.owner_mapping[owner]
    source = {key: value for key, value in row.items() if key not in {"owner_id", "provenance_json", "pages_json", "model_json"}}
    source["owner_id"] = portable
    records = [(table, identifier, row["purged_at"])]
    if kind == "material_version":
        material._schema(c, "learning_material_original", material._ORIGINAL_FIELDS)
        source["provenance"] = parse(row["provenance_json"].encode())
        original = material._row(c, "SELECT * FROM learning_material_original WHERE version_id=?", (identifier,))
        if original is not None and any(original[key] is not None for key in ("filename", "media_type", "content", "sha256")):
            fail("residual_body")
        source["original"] = {key: original[key] for key in ("version_id", "purged_at")} if original else None
        if original:
            records.append(("learning_material_original", identifier, original["purged_at"]))
        root_id = row["material_id"]
    else:
        source.update(pages=parse(row["pages_json"].encode()), model=parse(row["model_json"].encode()) if row["model_json"] else None)
        parent = c.execute("SELECT material_id,owner_id,purged_at,scope_kind,scope_id,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') FROM learning_task_material WHERE id=?", (row["source_version_id"],)).fetchone()
        if parent is None or parent[1] != owner or parent[2] is None or (parent[3], parent[4]) != (row["scope_kind"], row["scope_id"]) or not parent[5]:
            fail("source_tombstone_required")
        root_id = parent[0]
        if row["result_version_id"]:
            result = c.execute("SELECT material_id,owner_id,purged_at,scope_kind,scope_id,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') FROM learning_task_material WHERE id=?", (row["result_version_id"],)).fetchone()
            if result is None or result[0] != root_id or result[1] != owner or result[2] is None or (result[3], result[4]) != (row["scope_kind"], row["scope_id"]) or not result[5]:
                fail("result_tombstone_required")
    known = _fences(runtime.purges.all_fences(), runtime.workspace)
    candidates = [(key, root) for key, fence in known.items() for root in fence["target_roots"] if root == dict(kind="material_root", object_id=root_id) or kind == "material_version" and root == dict(kind=kind, object_id=identifier)]
    if not candidates:
        fail("scope_unprovable")
    purge_id, root = min(candidates, key=lambda item: encode(list(item)))
    body = dict(owner_id=portable, id=identifier, material_schema=5, source_kind=kind, source_body=source,
        baseline_fences=[purge_id], private_dispositions=[dict(source_table=table, key={"version_id" if table == "learning_material_original" else "id": identifier},
            purged_at=at, purge_id=purge_id, lineage_path=[root, dict(kind=table, object_id=identifier)], unavailable_fields=UNAVAILABLE[table]) for table, identifier, at in records])
    validate_body(body)
    return body


def project(c, revision, body, owner, read_blob, *, purge_fences):
    revision, body = validate_fences(revision, body, purge_fences)
    if not c.in_transaction:
        fail("transaction_required")
    material._mapping(c, owner, body["owner_id"])
    source, kind = body["source_body"], body["source_kind"]
    material._scope(c, source["scope_kind"], source["scope_id"], owner)
    values = {key: value for key, value in source.items() if key not in {"original", "provenance", "pages", "model"}}
    values["owner_id"] = owner
    if kind == "material_version":
        table = "learning_task_material"
        values["provenance_json"] = encode(source["provenance"]).decode()
        if c.execute("SELECT 1 FROM learning_task_material WHERE owner_id=? AND material_id=? AND version=? AND id<>?", (owner, source["material_id"], source["version"], source["id"])).fetchone():
            fail("version_collision")
        original = dict(version_id=source["id"], filename=None, media_type=None, content=None, sha256=None, purged_at=source["original"]["purged_at"]) if source["original"] else None
        old_original = material._row(c, "SELECT * FROM learning_material_original WHERE version_id=?", (source["id"],))
        if old_original != original:
            if old_original is not None:
                fail("original_collision")
    else:
        table = "learning_material_ocr"
        values.update(pages_json="[]", model_json=None)
        parent = c.execute("SELECT owner_id,material_id,purged_at,scope_kind,scope_id,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') FROM learning_task_material WHERE id=?", (source["source_version_id"],)).fetchone()
        roots = {item["lineage_path"][0]["object_id"] for item in body["private_dispositions"]}
        if parent is None or parent[0] != owner or parent[1] not in roots or parent[2] is None or (parent[3], parent[4]) != (source["scope_kind"], source["scope_id"]) or not parent[5]:
            fail("source_tombstone_required")
        if source["result_version_id"]:
            result = c.execute("SELECT owner_id,purged_at,scope_kind,scope_id,material_id,(title IS NULL AND content IS NULL AND url IS NULL AND json(provenance_json)='{}') FROM learning_task_material WHERE id=?", (source["result_version_id"],)).fetchone()
            if result is None or result[0] != owner or result[1] is None or (result[2], result[3]) != (source["scope_kind"], source["scope_id"]) or result[4] != parent[1] or not result[5]:
                fail("result_tombstone_required")
    old = material._row(c, "SELECT * FROM " + table + " WHERE id=?", (source["id"],))
    if old is not None and old != values:
        fail("existing_collision")
    if old is None:
        c.execute("INSERT INTO " + table + " (" + ",".join(values) + ") VALUES (" + ",".join("?" for _ in values) + ")", tuple(values.values()))
    if kind == "material_version" and original is not None and old_original is None:
        c.execute("INSERT INTO learning_material_original VALUES (?,?,?,?,?,?)", tuple(original.values()))
