"""Real material/OCR services produce typed snapshots and exact raw blobs."""
import copy
import hashlib
import json
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.db import Database
from app.core.commands import CreateDelegation, CreateLearningAction, CreateOutcome
from app.conversations import ConversationError
from app.learning_service import LearningService
from app.learning_domain import Principal
from app.learning_storage import open_learning_database
from app.material_files import prepare_material_file
from app.material_ocr import MaterialOCR
from app.materials import MaterialService
from app.providers import ProviderConfig
from app.question_discussion import QuestionDiscussionService
from app.verification import VerificationService
from app import sync_assessment
from app.sync_canonical import encode
from app.sync_material import (dependencies, lineage, project, represented_objects, required_blobs,
    snapshot, source_blobs, validate_payload)
from app.sync_storage import SyncStorageError, install_sync_schema
from test_learning_verifications import CHALLENGE, PASS, FakeConversations, response_transport
from test_material_file_inputs import image_bytes
from test_task_materials import material_service  # noqa: F401
from test_sync_assessment import PORTABLE, TARGET, packet, seed_dependencies


@pytest.fixture
def worlds(material_service, tmp_path):
    source = material_service
    target_db = open_learning_database(tmp_path / "material-target.sqlite3")
    target_main = Database(tmp_path / "material-main.sqlite3", Settings.from_env().migrations_dir)
    for db in (target_db, target_main):
        with db.transaction() as c:
            c.execute("INSERT INTO local_identity(id,device_id,display_name,created_at,updated_at) VALUES (?,?,?,?,?)", (TARGET, "target-device", "Synthetic", "now", "now"))
    for ordinary, owner in ((source.conversations.database, "owner"), (target_main, TARGET)):
        with ordinary.transaction() as c:
            for identifier in ("borrower", "coach-task"):
                c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES (?,?,?,?,?)", (identifier, owner, "Synthetic", "now", "now"))
            if owner == TARGET:
                c.execute("INSERT INTO conversation(id,identity_id,title,created_at,updated_at) VALUES ('chat',?,'Synthetic','now','now')", (owner,))
    def owned_conversation(owner, identifier):
        row = target_main.fetchone("SELECT * FROM conversation WHERE id=? AND identity_id=?", (identifier, owner))
        if row is None:
            raise ConversationError("not_found")
        return row
    target = MaterialService(SimpleNamespace(database=target_db, principal=lambda identity: Principal.user(identity["id"])),
        SimpleNamespace(database=target_main, owned_conversation=owned_conversation))
    for db, owner in ((source.db, "owner"), (target_db, TARGET)):
        install_sync_schema(db)
        with db.transaction() as c:
            c.execute("INSERT INTO sync_owner_map VALUES (?,?)", (owner, PORTABLE))
    yield source, target
    target_main.close()
    target_db.close()


def capture(service, kind, identifier):
    with service.db.transaction() as c:
        body = snapshot(c, kind, identifier, PORTABLE)
        blobs = source_blobs(c, kind, identifier)
    assert body is not None
    return packet(kind, body), body, blobs


def apply(service, revision, body, blobs=None):
    blobs = blobs or {}
    with service.db.transaction() as c:
        project(c, revision, body, TARGET, blobs.__getitem__)


def upload(service, *, scope="chat", raw=None, name="source.png"):
    raw = image_bytes() if raw is None else raw
    prepared = prepare_material_file(name, raw)
    return service.create({"id": "owner"}, "conversation", scope, title=name, content=prepared["content"],
        original=(raw, name, prepared["media_type"]), file_metadata=prepared)


@pytest.mark.asyncio
async def test_attachment_ocr_review_and_confirmed_history_projects_without_reexecution(worlds, monkeypatch):
    source, target = worlds
    version = upload(source)
    config = ProviderConfig(base_url="http://synthetic.invalid/v1", model="saved-ocr-model", api_key="LOCAL_SECRET")
    ocr = MaterialOCR(source, None, transport=response_transport(["合成转写正文"]))
    monkeypatch.setattr(ocr, "_runtime", lambda owner: (dict(id="LOCAL_PROVIDER", config_version=3), config, "LOCAL_MODEL"))
    created = await ocr.start({"id": "owner"}, "conversation", "chat", version["id"])
    job_id = created["job"]["id"]
    with source.db.transaction() as c:
        assert snapshot(c, "material_ocr", job_id, PORTABLE) is None
    await ocr.tasks[job_id]
    review = capture(source, "material_ocr", job_id)
    derived = ocr.confirm({"id": "owner"}, "conversation", "chat", version["id"], job_id, [{"number": 1, "text": "合成人工确认文字"}])
    packets = [capture(source, "material_version", version["id"]), capture(source, "material_version", derived["id"]), capture(source, "material_ocr", job_id)]
    other_material = upload(source, name="other.png")
    other_packet = capture(source, "material_version", other_material["id"])
    originals = copy.deepcopy(packets)
    monkeypatch.setattr("app.material_ocr.build_provider", lambda *_args, **_kwargs: pytest.fail("Never execute OCR on reception"))
    monkeypatch.setattr("app.material_ocr.render_material_page", lambda *_args, **_kwargs: pytest.fail("Never render on reception"))
    monkeypatch.setattr(MaterialOCR, "start", lambda *_args, **_kwargs: pytest.fail("Never start imported jobs"))
    apply(target, *packets[0])
    apply(target, *review)
    for revision, body, blobs in packets:
        validate_payload(revision, body)
        apply(target, revision, body, blobs)
        apply(target, revision, body, blobs)
        assert capture(target, revision["kind"], body["id"])[1] == body
    assert packets == originals
    assert target.db.fetchone("PRAGMA foreign_key_check") is None
    assert target.original({"id": TARGET}, "conversation", "chat", derived["id"])["content"] == image_bytes()
    assert target.db.fetchone("SELECT 1 FROM learning_material_library") is None
    assert target.db.fetchone("SELECT status FROM learning_material_ocr")[0] == "confirmed"
    payload = encode(packets[-1][1]) + encode(packets[1][1])
    assert all(marker not in payload for marker in (b"LOCAL_PROVIDER", b"LOCAL_MODEL", b"LOCAL_SECRET", b"base64"))
    assert b"saved-ocr-model" in payload
    descriptors = required_blobs(packets[0][0], packets[0][1])
    assert descriptors == [dict(sha256=hashlib.sha256(image_bytes()).hexdigest(), byte_length=len(image_bytes()), codec="raw")]
    assert required_blobs(packets[1][0], packets[1][1]) == []
    assert ("material_root", version["material_id"]) in lineage("material_version", packets[0][1])
    assert ("learning_material_ocr", job_id) in represented_objects("material_ocr", packets[-1][1])
    apply(target, *other_packet)
    forged = copy.deepcopy(packets[-1][1])
    forged["result_version_id"] = other_material["id"]
    with pytest.raises(SyncStorageError, match="result_identity"):
        apply(target, packet("material_ocr", forged), forged)
    assert target.db.fetchone("SELECT result_version_id FROM learning_material_ocr WHERE id=?", (job_id,))[0] == derived["id"]


def test_membership_removal_preserves_lifecycle_originals_other_links_and_shared_blobs(worlds):
    source, target = worlds
    first = upload(source, raw=b"same original bytes", name="first.txt")
    second = upload(source, scope="coach-task", raw=b"same original bytes", name="second.txt")
    for version in (first, second):
        source.store_in_library({"id": "owner"}, "conversation", version["scope_id"], version["material_id"])
        source.use_library({"id": "owner"}, "conversation", "borrower", version["id"])
        apply(target, *capture(source, "material_version", version["id"]))
        apply(target, *capture(source, "material_membership", version["material_id"]))
    assert target.library_visible(TARGET, first["material_id"])
    source.remove_from_library({"id": "owner"}, first["material_id"])
    hidden = capture(source, "material_membership", first["material_id"])
    assert hidden[1]["in_library"] and hidden[1]["library_removed_at"]
    apply(target, *hidden)
    assert target.in_library(TARGET, first["material_id"]) and not target.library_visible(TARGET, first["material_id"])
    assert target.original({"id": TARGET}, "conversation", "borrower", first["id"])["content"] == b"same original bytes"
    with source.db.transaction() as c:
        c.execute("DELETE FROM learning_material_link WHERE owner_id='owner' AND version_id=?", (first["id"],))
    removed = capture(source, "material_membership", first["material_id"])
    apply(target, *removed)
    apply(target, *removed)
    assert target.linked_versions(TARGET, "conversation", "borrower") == {second["id"]}
    assert target.db.fetchone("SELECT COUNT(*) FROM learning_material_original WHERE content=?", (b"same original bytes",))[0] == 2
    assert ("conversation", "chat", "organization") in dependencies("material_membership", removed[1])
    assert ("material_version", first["id"], "content") in dependencies("material_membership", removed[1])
    assert capture(target, "material_membership", first["material_id"])[1] == removed[1]


def test_obsidian_and_web_provenance_remain_displayable_without_local_connection_authority(worlds):
    source, target = worlds
    raw = "# 合成笔记\n正文".encode()
    saved = source.capture_obsidian({"id": "owner"}, "conversation", "chat", connection_id="LOCAL_CONNECTION",
        vault_name="Synthetic Vault", relative_path="notes/合成.md", byte_sha256=hashlib.sha256(raw).hexdigest(),
        line_count=2, title="合成笔记", filename="合成.md", content=raw.decode(), raw=raw)
    original = capture(source, "material_version", saved["id"])
    assert "connection_id" not in original[1]["provenance"]
    apply(target, *original)
    apply(target, *capture(source, "material_membership", saved["material_id"]))
    assert target.original({"id": TARGET}, "conversation", "chat", saved["id"])["content"] == raw
    assert original[1]["provenance"]["relative_path"] == "notes/合成.md"
    scoped = source.capture_obsidian({"id": "owner"}, "conversation", "chat", connection_id="SECOND_LOCAL_CONNECTION",
        vault_name="Synthetic Vault", relative_path="notes/临时引用.md", byte_sha256=hashlib.sha256(raw).hexdigest(),
        line_count=2, title="局部引用", filename="临时引用.md", content=raw.decode(), raw=raw, store_in_library=False)
    scoped_packet = capture(source, "material_version", scoped["id"])
    apply(target, *scoped_packet)
    assert scoped_packet[1]["provenance"]["retrieval_scope"] == {"kind": "conversation", "id": "chat"}
    assert not target.in_library(TARGET, scoped["material_id"])
    with source.conversations.database.transaction() as c:
        c.execute("INSERT INTO ai_run(id,identity_id,conversation_id,status,config_snapshot_json,created_at,updated_at) VALUES ('web-run','owner','coach-task','succeeded',?,'now','now')", (json.dumps(dict(search_trace=dict(items=[dict(text="合成保存的网页正文", url="https://docs.python.org/3/", content_kind="page", retrieved_at="now", content_truncated=False)]))),))
    web = source.create({"id": "owner"}, "conversation", "coach-task", title="网页", web_run_id="web-run", web_item_index=0)
    web_packet = capture(source, "material_version", web["id"])
    apply(target, *web_packet)
    assert web_packet[1]["content_kind"] == "page" and web_packet[1]["content"] == "合成保存的网页正文"
    assert ("ordinary_answer", "web-run", "content") in dependencies("material_version", web_packet[1])
    assert capture(target, "material_version", web["id"])[1] == web_packet[1]


@pytest.mark.asyncio
async def test_real_discussion_origin_and_borrowed_conversation_keep_exact_version_scopes(worlds):
    source, target = worlds
    learning, owner = LearningService(source.db), Principal.user("owner")
    action = learning.core.execute(owner, CreateLearningAction(title="合成讨论行动", context_key="synthetic"), "material-action")
    outcome = learning.core.execute(owner, CreateOutcome(object_description="合成成果", behavior="解释", context_key="synthetic"), "material-outcome")
    delegation = learning.core.execute(owner, CreateDelegation(action_id=action["id"], outcome_id=outcome["id"], boundaries="合成边界", stop_conditions="解释", expected_version=1), "material-delegation")
    verification = VerificationService(learning, FakeConversations(), transport=response_transport([CHALLENGE, PASS]))
    current = await verification.start({"id": "owner"}, dict(action_id=action["id"], delegation_id=delegation["id"], mode="ai_challenge"), "material-verification")
    current = await verification.submit({"id": "owner"}, current["id"], dict(responses={"q1": "合成作答"}, request_key="material-answer"))
    current = await verification.evaluate({"id": "owner"}, current["id"], current["latest_submission_id"], "material-evaluate")
    discussion = QuestionDiscussionService(verification).create({"id": "owner"}, current["id"], current["latest_submission_id"], "q1", "material-discussion")
    seed_dependencies(source.db, target.db)
    for kind, identifier in (("verification", current["id"]), ("question_discussion", discussion["id"])):
        with source.db.transaction() as c:
            body = sync_assessment.snapshot(c, kind, identifier, PORTABLE)
        with target.db.transaction() as c:
            sync_assessment.project(c, packet(kind, body), body, TARGET, lambda _: pytest.fail("No raw dependency"))
    first = source.create({"id": "owner"}, "discussion", discussion["id"], title="讨论附件", content="原始讨论正文", original=(b"discussion original", "discussion.txt", "text/plain"))
    source.store_in_library({"id": "owner"}, "discussion", discussion["id"], first["material_id"])
    source.use_library({"id": "owner"}, "conversation", "borrower", first["id"])
    second = source.create({"id": "owner"}, "conversation", "borrower", title="另处修订", content="新版本正文", material_id=first["material_id"])
    for version in (first, second):
        captured = capture(source, "material_version", version["id"])
        apply(target, *captured)
        assert capture(target, "material_version", version["id"])[1] == captured[1]
    membership = capture(source, "material_membership", first["material_id"])
    apply(target, *membership)
    assert target.original({"id": TARGET}, "conversation", "borrower", first["id"])["content"] == b"discussion original"
    assert target.original({"id": TARGET}, "discussion", discussion["id"], first["id"])["content"] == b"discussion original"
    refs = dependencies("material_membership", membership[1])
    assert ("learning_question_discussion", discussion["id"], "organization") in refs
    assert ("conversation", "borrower", "organization") in refs
    assert target.db.fetchone("PRAGMA foreign_key_check") is None


def test_blob_verification_capacity_unknown_fields_immutability_and_version_collisions(worlds, monkeypatch):
    source, target = worlds
    saved = upload(source, raw=b"complete raw text", name="notes.txt")
    revision, body, blobs = capture(source, "material_version", saved["id"])
    with pytest.raises(SyncStorageError, match="original_digest"):
        apply(target, revision, body, {body["original"]["sha256"]: b"wrong bytes"})
    assert target.db.fetchone("SELECT 1 FROM learning_task_material") is None
    apply(target, revision, body, blobs)
    forged = copy.deepcopy(body)
    forged["id"] = "other-version-id"
    forged["original"]["version_id"] = forged["id"]
    with pytest.raises(SyncStorageError, match="version_collision"):
        apply(target, packet("material_version", forged), forged, blobs)
    for mutate in (
        lambda value: value["provenance"].update(cookie="PRIVATE"),
        lambda value: value["original"].update(base64="PRIVATE"),
        lambda value: value["original"].update(filename="C:\\private\\secret.txt"),
    ):
        forged = copy.deepcopy(body)
        mutate(forged)
        with pytest.raises(SyncStorageError):
            validate_payload(packet("material_version", forged), forged)
    calls = []
    monkeypatch.setattr("app.sync_material.ensure_capacity", lambda count: calls.append(count))
    with source.db.transaction() as c:
        assert source_blobs(c, "material_version", saved["id"]) == blobs
    assert calls == [len(b"complete raw text")]
    with source.db.transaction() as c:
        c.execute("UPDATE learning_material_original SET sha256=? WHERE version_id=?", ("0" * 64, saved["id"]))
    with pytest.raises(SyncStorageError, match="original_digest"):
        with source.db.transaction() as c:
            source_blobs(c, "material_version", saved["id"])
    with source.db.transaction() as c:
        c.execute("ALTER TABLE learning_task_material ADD COLUMN unclassified_future_field TEXT")
    with pytest.raises(SyncStorageError, match="unclassified_columns"):
        capture(source, "material_version", saved["id"])


def test_owner_and_permanent_erasure_cannot_be_overridden_by_old_material_put(worlds):
    source, target = worlds
    saved = upload(source, raw=b"private original", name="private.txt")
    captured = capture(source, "material_version", saved["id"])
    apply(target, *captured)
    with target.db.transaction() as c:
        c.execute("UPDATE learning_task_material SET owner_id='foreign-owner' WHERE id=?", (saved["id"],))
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply(target, *captured)
    with target.db.transaction() as c:
        c.execute("UPDATE learning_task_material SET owner_id=?,purged_at='erased',title=NULL,content=NULL,url=NULL,provenance_json='{}' WHERE id=?", (TARGET, saved["id"]))
    with pytest.raises(SyncStorageError, match="purged_content"):
        apply(target, *captured)
    assert target.db.fetchone("SELECT content FROM learning_material_original WHERE version_id=?", (saved["id"],))[0] is None
