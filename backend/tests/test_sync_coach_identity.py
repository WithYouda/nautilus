"""Coach open creates identity history; import remains SQL-only and grant-free."""
import copy
from threading import RLock
from types import SimpleNamespace

import pytest

from app.coach_conversation import CoachConversationService
from app.conversations import ConversationService
from app.learning_domain import Principal
from app.learning_storage import open_learning_database
from app import sync_coach_identity as role_adapter
from app import sync_conversation as main_adapter
from app.sync_storage import SyncStorageError
from test_ai_conversations import authorize, make_client
from test_sync_conversation import PORTABLE, TARGET, capture, mapped, packet, receiver  # noqa: F401


@pytest.fixture
def roles(tmp_path):
    with make_client(tmp_path / "coach-source", lambda _: pytest.fail("Coach identity never calls a model")) as client:
        authorize(client)
        owner = client.app.state.auth.ensure_local_identity()["id"]
        response = client.post("/api/learning/coach/conversations", json={"request_key": "identity-open"})
        assert response.status_code == 200, response.text
        cid = response.json()["conversation"]["id"]
        source_main, source_learning = client.app.state.database, client.app.state.learning.database
        mapped(source_main, owner)
        mapped(source_learning, owner)
        target = open_learning_database(tmp_path / "coach-target.sqlite3")
        with target.transaction() as c:
            for identifier in (TARGET, "other-owner"):
                c.execute("INSERT INTO local_identity(id,device_id,display_name,created_at,updated_at) VALUES (?,?,?,?,?)", (identifier, identifier + "-device", "Synthetic", "now", "now"))
        mapped(target, TARGET)
        yield SimpleNamespace(client=client, owner=owner, cid=cid, main=source_main, source=source_learning, target=target)
        target.close()


def role_packet(db, cid):
    with db.transaction() as c:
        body = role_adapter.snapshot(c, "coach_conversation_role", cid, PORTABLE)
    assert body is not None
    revision = packet("coach_conversation_role", body)
    role_adapter.validate_payload(revision, body)
    return revision, body


def apply_role(db, item):
    with db.transaction() as c:
        role_adapter.project(c, *item, TARGET, lambda _: pytest.fail("No role blobs"))


def test_actual_open_identity_role_and_cross_owner_info_without_execution(roles, receiver, monkeypatch):
    ctx = roles
    identity = capture(ctx.main, "conversation_identity", ctx.cid)
    metadata = capture(ctx.main, "conversation", ctx.cid)
    role = role_packet(ctx.source, ctx.cid)
    assert role_adapter.SCHEMA_VERSION == 2
    assert role_adapter.dependencies("coach_conversation_role", role[1]) == [("conversation", ctx.cid, "organization")]
    assert ("learning_coach_conversation", ctx.cid) in role_adapter.represented_objects("coach_conversation_role", role[1])
    assert role_adapter.required_blobs(*role) == []
    assert set(role[1]) == {"id", "owner_id", "conversation_id", "role_version", "created_at", "updated_at", "purged_at"}
    original = copy.deepcopy(role)
    monkeypatch.setattr(CoachConversationService, "open", lambda *a, **k: pytest.fail("Never reopen an imported coach"))
    monkeypatch.setattr(ConversationService, "create_conversation", lambda *a, **k: pytest.fail("Never execute imported identity"))
    monkeypatch.setattr("app.providers.build_provider", lambda *a, **k: pytest.fail("Never call imported model"))
    with receiver.transaction() as c:
        main_adapter.project(c, *identity, TARGET, lambda _: b"")
        main_adapter.project(c, *metadata, TARGET, lambda _: b"")
    apply_role(ctx.target, role)
    before = dict(ctx.target.fetchone("SELECT * FROM learning_coach_conversation WHERE conversation_id=?", (ctx.cid,)))
    apply_role(ctx.target, role)
    assert dict(ctx.target.fetchone("SELECT * FROM learning_coach_conversation WHERE conversation_id=?", (ctx.cid,))) == before
    chats = ConversationService(receiver, None, None)
    chats.materials = SimpleNamespace(lock=RLock())
    learning = SimpleNamespace(database=ctx.target, principal=lambda identity: Principal.user(identity["id"]))
    service = CoachConversationService(learning, chats)
    chats.coach_conversations = service
    actual = service.info(service.require(TARGET, ctx.cid))
    expected = ctx.client.app.state.conversations.coach_conversations.info(dict(ctx.source.fetchone("SELECT * FROM learning_coach_conversation WHERE owner_id=? AND conversation_id=?", (ctx.owner, ctx.cid))))
    assert actual == expected and actual["role"] == "coach"
    assert role_packet(ctx.target, ctx.cid)[1] == role[1]
    assert role == original
    for table in ("learning_event", "learning_coach_request", "learning_coach_reminder_settings", "learning_session"):
        assert ctx.target.fetchone(f"SELECT COUNT(*) FROM {table}")[0] == 0
    assert receiver.fetchone("SELECT COUNT(*) FROM ai_run")[0] == 0
    assert receiver.fetchone("SELECT COUNT(*) FROM provider_profile")[0] == 0
    assert ctx.target.fetchone("PRAGMA foreign_key_check") is None
    assert receiver.fetchone("PRAGMA foreign_key_check") is None


def test_role_unknown_fields_owner_creation_and_purge_cannot_revive(roles):
    ctx = roles
    role = role_packet(ctx.source, ctx.cid)
    for key in ("provider_profile_id", "permissions", "execute", "future_field"):
        body = role[1] | {key: "forbidden"}
        with pytest.raises(SyncStorageError):
            role_adapter.validate_payload(packet("coach_conversation_role", body), body)
    for changes in ({"owner_id": "foreign-workspace"}, {"id": "other-id"}, {"role_version": 2}, {"purged_at": "purged"}):
        body = role[1] | changes
        with pytest.raises(SyncStorageError):
            apply_role(ctx.target, (packet("coach_conversation_role", body), body))
    with ctx.source.transaction() as c:
        with pytest.raises(SyncStorageError, match="owner_mismatch"):
            role_adapter.snapshot(c, "coach_conversation_role", ctx.cid, "foreign-workspace")
    with ctx.target.transaction() as c:
        c.execute("INSERT INTO learning_coach_conversation VALUES ('other-owner',?,1,'then','then',NULL)", (ctx.cid,))
    with pytest.raises(SyncStorageError, match="owner_mismatch"):
        apply_role(ctx.target, role)
    with ctx.target.transaction() as c:
        c.execute("DELETE FROM learning_coach_conversation WHERE owner_id='other-owner'")
    apply_role(ctx.target, role)
    changed = role[1] | {"created_at": "rewritten"}
    with pytest.raises(SyncStorageError, match="immutable_content"):
        apply_role(ctx.target, (packet("coach_conversation_role", changed), changed))
    changed = role[1] | {"updated_at": "later"}
    apply_role(ctx.target, (packet("coach_conversation_role", changed), changed))
    saved = ctx.target.fetchone("SELECT created_at,updated_at FROM learning_coach_conversation WHERE conversation_id=?", (ctx.cid,))
    assert saved[0] == role[1]["created_at"] and saved[1] == "later"
    for db in (ctx.source, ctx.target):
        with db.transaction() as c:
            c.execute("UPDATE learning_coach_conversation SET purged_at='purged' WHERE conversation_id=?", (ctx.cid,))
    with ctx.source.transaction() as c:
        with pytest.raises(SyncStorageError, match="purged_content"):
            role_adapter.snapshot(c, "coach_conversation_role", ctx.cid, PORTABLE)
    with pytest.raises(SyncStorageError, match="purged_content"):
        apply_role(ctx.target, role)
    assert ctx.target.fetchone("SELECT purged_at FROM learning_coach_conversation WHERE conversation_id=?", (ctx.cid,))[0] == "purged"
    with ctx.source.transaction() as c:
        c.execute("ALTER TABLE learning_coach_conversation ADD COLUMN future_grant TEXT")
        with pytest.raises(SyncStorageError, match="unclassified_columns"):
            role_adapter.snapshot(c, "coach_conversation_role", ctx.cid, PORTABLE)
