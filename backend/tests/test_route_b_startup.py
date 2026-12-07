from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import http_routes
from app.main import create_app
from app.warm_projection import (
    WarmProjection,
    canonical_cache_key,
    db_stamp,
    is_cacheable_path,
    secrets_sha256,
)
from conftest import build_settings


def test_deferred_http_routes_cover_all_five_modules_without_cascade(tmp_path: Path) -> None:
    non_api_skipped = http_routes._owners_for_scope({"type": "http", "method": "GET", "path": "/assets/index.js"})
    assert non_api_skipped == frozenset()

    samples = [
        ("GET", "/api/health", {"system"}),
        ("GET", "/api/auth/status", {"auth"}),
        ("GET", "/api/me", {"auth"}),
        ("GET", "/api/learning/home/overview", {"home"}),
        ("GET", "/api/learning/home/conversations", {"home"}),
        ("GET", "/api/learning/state", {"learning"}),
        ("GET", "/api/learning/records", {"learning"}),
        ("GET", "/api/learning/plans/p1/organization", {"plan_organization", "learning_paths", "commitments"}),
        ("GET", "/api/learning/plans/p1/commitments", {"commitments"}),
        ("GET", "/api/learning/plans/p1/path", {"learning_paths"}),
        ("GET", "/api/materials/library", {"materials"}),
        ("GET", "/api/ai/provider", {"provider_status"}),
        ("GET", "/api/ai/conversations/c1", {"ai"}),
        ("POST", "/api/ai/providers/p1/balance", {"ai"}),
        ("GET", "/api/conversation-state/conversation/c1", {"conversation_state"}),
        ("GET", "/api/model-config/global/default", {"model_control"}),
        ("GET", "/api/preferences", {"preferences"}),
        ("GET", "/api/sync/revision", {"sync"}),
        ("GET", "/api/diagnostics/settings", {"diagnostics"}),
    ]
    for method, path, expected in samples:
        owners = http_routes._owners_for_scope({"type": "http", "method": method, "path": path})
        assert owners == expected, f"{method} {path} -> {owners}"

    settings = build_settings(tmp_path / "deferred")
    app = create_app(settings, defer_http_routes=True)
    with TestClient(app) as client:
        with patch.object(http_routes, "_router", wraps=http_routes._router) as loaded:
            resp = client.get("/api/materials/library")
            assert resp.status_code == 401
            groups = {call.args[0] for call in loaded.call_args_list}
            assert groups == {"materials"}


def test_warm_projection_stamps_and_non_secret_capture(tmp_path: Path) -> None:
    settings = build_settings(tmp_path / "warm")
    root = settings.data_dir
    app = create_app(settings, defer_http_routes=True)

    assert is_cacheable_path("/api/preferences")
    assert is_cacheable_path("/api/learning/state")
    assert is_cacheable_path("/api/materials/library")
    assert is_cacheable_path("/api/ai/conversations/abc-123")
    assert is_cacheable_path("/api/ai/conversations/abc-123/context")
    assert not is_cacheable_path("/api/ai/conversations/abc-123/context/compact")
    assert not is_cacheable_path("/api/auth/status")
    assert not is_cacheable_path("/api/me")
    assert not is_cacheable_path("/api/sync/revision")
    assert not is_cacheable_path("/api/learning/home/clock")
    assert not is_cacheable_path("/api/ai/providers/p1/balance-last")
    assert canonical_cache_key("/api/learning/home/overview", "timezone=Asia%2FShanghai") == "/api/learning/home/overview?timezone=Asia%2FShanghai"

    with TestClient(app) as client:
        main_db = settings.database_path
        learning_db = settings.learning_database_path
        secrets = settings.credentials_dir / "secrets.enc"
        stamp_before = db_stamp(main_db)

        warm = WarmProjection(root, main_db, learning_db, secrets)
        count = warm.refresh_from_app(app)
        assert count >= 15

        cache_path = root / "runtime" / "warm-cache.sqlite3"
        assert cache_path.is_file()
        conn = sqlite3.connect(str(cache_path))
        try:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            assert meta["schema_version"] == "1"
            assert meta["main_stamp"] == db_stamp(main_db)
            assert meta["learning_stamp"] == db_stamp(learning_db)
            assert meta["secrets_sha256"] == secrets_sha256(secrets)
            keys = {row[0] for row in conn.execute("SELECT cache_key FROM entries").fetchall()}
            assert "/api/preferences" in keys
            assert "/api/learning/state" in keys
            assert "/api/learning/home/conversations" in keys
            assert "/api/materials/library" in keys
            assert "/api/ai/providers" in keys
            assert "/api/diagnostics/settings" in keys
            entries = dict(conn.execute("SELECT cache_key, body FROM entries").fetchall())
        finally:
            conn.close()

        # Every single warm-cache entry must match the live FastAPI HTTP response type & top-level contract!
        token = settings.runtime_token_path.read_text()
        assert client.post("/api/auth/authorize", json={"access_token": token}).status_code == 200
        for cache_key, body in entries.items():
            resp = client.get(cache_key)
            assert resp.status_code == 200, f"GET {cache_key} -> {resp.status_code}"
            live = resp.json()
            cached = json.loads(body)
            assert type(cached) is type(live), f"Type mismatch on {cache_key}: {type(cached)} vs {type(live)}"
            if isinstance(live, dict):
                assert set(cached.keys()) == set(live.keys()), f"Key mismatch on {cache_key}: {set(cached.keys())} vs {set(live.keys())}"

        owner = app.state.auth.ensure_local_identity()["id"]
        app.state.conversations.create_conversation(owner, title="Stamp Check")
        assert db_stamp(main_db) != stamp_before

        warm.clear()
        conn = sqlite3.connect(str(cache_path))
        try:
            assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
        finally:
            conn.close()
        warm.close()


def test_local_runtime_commit_native_run_and_fast_db_check(tmp_path: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "native" / "python-probe" / "app" / "src" / "main" / "python"))
    import local_runtime

    settings = build_settings(tmp_path / "native_run")
    root = settings.data_dir
    app = create_app(settings)
    migrations = settings.migrations_dir
    assert not local_runtime._can_skip_full_db_upgrade(root, migrations, False)
    local_runtime._write_startup_verified(root, migrations)
    assert local_runtime._can_skip_full_db_upgrade(root, migrations, False)
    assert not local_runtime._can_skip_full_db_upgrade(root, migrations, True)

    with TestClient(app):
        payload = {
            "run_id": "run-native-1",
            "conversation_id": "conv-native-1",
            "new_conversation": True,
            "conversation_title": "冷启动测试问题",
            "client_message_id": "client-msg-1",
            "user_message_id": "user-msg-1",
            "assistant_message_id": "asst-msg-1",
            "parent_message_id": None,
            "user_content": "什么是梯度下降？",
            "assistant_content": "梯度下降是一种迭代优化方法。",
            "reasoning_content": "先定义核心概念。",
            "status": "succeeded",
            "provider_profile_id": "",
            "provider_model_id": None,
            "provider_kind": "openai_compatible",
            "model": "deepseek-chat",
        }
        assert local_runtime._commit_native_run_on_app(app, payload) is True
        assert local_runtime._commit_native_run_on_app(app, payload) is True

        owner = app.state.auth.ensure_local_identity()["id"]
        detail = app.state.conversations.conversation_detail(owner, "conv-native-1")
        assert len(detail["messages"]) == 2
        assert detail["messages"][0]["content"] == "什么是梯度下降？"
        assert detail["messages"][1]["content"] == "梯度下降是一种迭代优化方法。"
        assert detail["messages"][1]["reasoning_content"] == "先定义核心概念。"
        assert detail["messages"][1]["status"] == "complete"
