"""Owner-scoped, non-secret cold-launch read projection for Android Route B.

Stores only public GET JSON payloads already exposed to the authenticated local
frontend, validated against SQLite file/WAL stamps and secrets.enc digest.
Never persists API keys, session tokens, cookies, or raw credential entries.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

logger = logging.getLogger("nautilus.warm_projection")

SCHEMA_VERSION = "1"
MAX_ENTRY_BYTES = 512 * 1024

EXACT_CACHEABLE = frozenset({
    "/api/preferences",
    "/api/profiles",
    "/api/learning/home/overview",
    "/api/learning/home/conversations",
    "/api/learning/home/conversation-hub",
    "/api/learning/coach",
    "/api/learning/coach/reminders",
    "/api/learning/coach/reminders/settings",
    "/api/learning/coach/conversations",
    "/api/learning/coach/settings",
    "/api/learning/state",
    "/api/learning/records",
    "/api/learning/verifications",
    "/api/learning/delayed-follow-ups",
    "/api/materials/library",
    "/api/ai/provider",
    "/api/ai/providers",
    "/api/ai/conversations",
    "/api/ai/context",
    "/api/ai/model-ability-specs",
    "/api/diagnostics/settings",
    "/api/generative-ui",
    "/api/search/settings",
    "/api/search/catalog",
    "/api/personas",
    "/api/adaptive-learning",
    "/api/material-ocr/settings",
    "/api/obsidian/connection",
    "/api/sync/status",
    "/api/sync/conflicts",
})


def is_cacheable_path(path: str) -> bool:
    if not path or not path.startswith("/api/"):
        return False
    if path in EXACT_CACHEABLE:
        return True
    if path.startswith("/api/learning/home/resume/"):
        return True
    if path.startswith("/api/learning/records/") and path.count("/") == 4:
        return True
    if path.startswith("/api/learning/plans/"):
        return path.endswith(("/organization", "/commitments", "/path"))
    if path.startswith("/api/materials/conversation/") and "/versions/" not in path:
        return True
    if path.startswith("/api/ai/conversations/"):
        parts = path.split("/")
        return len(parts) == 5 or (len(parts) == 6 and parts[5] in ("config", "context"))
    if path.startswith("/api/conversation-state/") and path.count("/") == 4:
        return True
    if path.startswith("/api/model-config/") and path.count("/") == 4:
        return True
    return False


def canonical_cache_key(path: str, query_string: str = "") -> str:
    if not query_string:
        return path
    pairs = sorted(parse_qsl(query_string, keep_blank_values=True))
    return f"{path}?{urlencode(pairs)}" if pairs else path


def db_stamp(path: Path) -> str:
    """Portable SQLite DB + WAL fingerprint identical to Java NativeFastApi.dbStamp."""
    try:
        st = os.stat(path)
        with path.open("rb") as handle:
            hdr = handle.read(28)
        chg = hdr[24:28].hex() if len(hdr) >= 28 else ""
        main_part = f"{st.st_ino}:{st.st_size}:{chg}"
    except OSError:
        return "missing"

    wal = Path(str(path) + "-wal")
    try:
        wst = os.stat(wal)
        with wal.open("rb") as handle:
            whdr = handle.read(24)
            wsalt = whdr[16:24].hex() if len(whdr) >= 24 else ""
            tail_size = min(16, wst.st_size)
            if tail_size > 0:
                handle.seek(wst.st_size - tail_size)
                wtail = handle.read(tail_size).hex()
            else:
                wtail = ""
        wal_part = f"{wst.st_ino}:{wst.st_size}:{wsalt}:{wtail}"
    except OSError:
        wal_part = "none"
    return f"{main_part}|{wal_part}"


def secrets_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(8192), b""):
                digest.update(chunk)
    except OSError:
        pass
    return digest.hexdigest()


class WarmProjection:
    def __init__(self, root: Path, main_db: Path, learning_db: Path, secrets_path: Path) -> None:
        self.root = root
        self.main_db = main_db
        self.learning_db = learning_db
        self.secrets_path = secrets_path
        self.cache_path = root / "runtime" / "warm-cache.sqlite3"
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._refresh_task: asyncio.Task | None = None
        self._closed = False

    def _open(self) -> sqlite3.Connection:
        if self._conn is None:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.cache_path), check_same_thread=False, isolation_level=None)
            try:
                os.chmod(self.cache_path, 0o600)
            except OSError:
                pass
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=2000")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entries (
                    owner_id TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    status INTEGER NOT NULL,
                    content_type TEXT NOT NULL,
                    body TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_id, cache_key)
                )
                """
            )
            self._conn = conn
        return self._conn

    def _write_meta(self, conn: sqlite3.Connection, owner_id: str) -> None:
        rows = [
            ("schema_version", SCHEMA_VERSION),
            ("owner_id", owner_id),
            ("main_stamp", db_stamp(self.main_db)),
            ("learning_stamp", db_stamp(self.learning_db)),
            ("secrets_sha256", secrets_sha256(self.secrets_path)),
            ("updated_at", datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")),
        ]
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            rows,
        )

    def put_raw(self, owner_id: str, cache_key: str, status: int, content_type: str, body: str) -> None:
        if self._closed or len(body.encode("utf-8")) > MAX_ENTRY_BYTES:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        with self._lock:
            if self._closed:
                return
            try:
                conn = self._open()
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO entries(owner_id, cache_key, status, content_type, body, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_id, cache_key) DO UPDATE SET
                        status=excluded.status,
                        content_type=excluded.content_type,
                        body=excluded.body,
                        updated_at=excluded.updated_at
                    """,
                    (owner_id, cache_key, status, content_type, body, now),
                )
                self._write_meta(conn, owner_id)
                conn.execute("COMMIT")
            except Exception:
                try:
                    if self._conn is not None and self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                except Exception:
                    pass

    def put_batch(self, owner_id: str, items: list[tuple[str, Any]], *, replace: bool = False) -> None:
        if self._closed:
            return
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        encoded: list[tuple[str, str, int, str, str, str]] = []
        for cache_key, payload in items:
            try:
                body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
            except (TypeError, ValueError):
                continue
            if len(body.encode("utf-8")) <= MAX_ENTRY_BYTES:
                encoded.append((owner_id, cache_key, 200, "application/json", body, now))
        with self._lock:
            if self._closed:
                return
            try:
                conn = self._open()
                conn.execute("BEGIN IMMEDIATE")
                if replace:
                    conn.execute("DELETE FROM entries WHERE owner_id = ?", (owner_id,))
                conn.executemany(
                    """
                    INSERT INTO entries(owner_id, cache_key, status, content_type, body, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_id, cache_key) DO UPDATE SET
                        status=excluded.status,
                        content_type=excluded.content_type,
                        body=excluded.body,
                        updated_at=excluded.updated_at
                    """,
                    encoded,
                )
                self._write_meta(conn, owner_id)
                conn.execute("COMMIT")
            except Exception:
                try:
                    if self._conn is not None and self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                except Exception:
                    pass

    def clear(self) -> None:
        with self._lock:
            try:
                if self._conn is not None:
                    self._conn.execute("BEGIN IMMEDIATE")
                    self._conn.execute("DELETE FROM entries")
                    self._conn.execute("DELETE FROM meta")
                    self._conn.execute("COMMIT")
                elif self.cache_path.exists():
                    for suffix in ("", "-wal", "-shm"):
                        target = Path(str(self.cache_path) + suffix)
                        if target.exists():
                            target.unlink()
            except Exception:
                try:
                    if self._conn is not None and self._conn.in_transaction:
                        self._conn.execute("ROLLBACK")
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def refresh_from_app(self, app: Any) -> int:
        """Build authoritative non-secret cold-launch snapshots across all 5 modules."""
        if self._closed:
            return 0
        state = app.state
        identity = state.auth.ensure_local_identity()
        owner = identity["id"]
        entries: list[tuple[str, Any]] = []

        def capture(key: str, fn) -> Any:
            try:
                value = fn()
                entries.append((key, value))
                return value
            except Exception:
                return None

        prefs = capture("/api/preferences", lambda: state.preferences.get(owner))
        capture("/api/profiles", lambda: state.profiles.listing())
        tz = None
        if isinstance(prefs, dict):
            tz = prefs.get("statistics_timezone")
        default_tz = tz or identity.get("timezone") or "Asia/Shanghai"

        from .routers import home as home_router
        from .learning_records import LearningRecords
        from .delayed_follow_up import DelayedFollowUpService

        class _FakeRequest:
            def __init__(self, a):
                self.app = a

        fake_req = _FakeRequest(app)

        for tz_name in dict.fromkeys([default_tz, "Asia/Shanghai", "UTC"]):
            if tz_name:
                capture(
                    canonical_cache_key("/api/learning/home/overview", f"timezone={tz_name}"),
                    lambda z=tz_name: home_router.overview(fake_req, timezone=z, identity=identity),
                )
        capture("/api/learning/home/overview", lambda: home_router.overview(fake_req, timezone=default_tz, identity=identity))
        hub = capture("/api/learning/home/conversations", lambda: home_router.conversations(fake_req, identity=identity))
        from .conversation_hub import Hub
        capture("/api/learning/home/conversation-hub", lambda: Hub(state, identity).list())
        capture("/api/learning/coach?scope=global", lambda: state.background_coach.view(identity, "global", None))
        capture("/api/learning/coach", lambda: state.background_coach.view(identity, "global", None))
        capture("/api/learning/coach/settings", lambda: state.background_coach.get_settings(identity))
        capture("/api/learning/coach/reminders", lambda: state.coach_reminders.view(identity))
        capture("/api/learning/coach/reminders/settings", lambda: state.coach_reminders.settings(identity))
        capture("/api/learning/coach/conversations", lambda: state.coach_conversations.list(identity))

        learning_state = capture("/api/learning/state", lambda: state.learning.overview(identity))
        if isinstance(learning_state, dict):
            for plan in (learning_state.get("plans") or [])[:12]:
                pid = plan.get("id")
                if not pid:
                    continue
                capture(f"/api/learning/plans/{pid}/organization", lambda p=pid: state.plan_organization.organization(identity, p))
                capture(f"/api/learning/plans/{pid}/commitments", lambda p=pid: state.commitments.data(identity, p))
                capture(f"/api/learning/plans/{pid}/path", lambda p=pid: state.learning_paths.data(identity, p))
                capture(f"/api/model-config/plan/{pid}", lambda p=pid: state.model_control.get(owner, "plan", p))
                capture(
                    canonical_cache_key("/api/learning/coach", f"scope=plan&plan_id={pid}"),
                    lambda p=pid: state.background_coach.view(identity, "plan", p),
                )

        records_svc = LearningRecords(state.verification)
        records = capture("/api/learning/records", lambda: records_svc.list(identity))
        capture("/api/learning/verifications", lambda: state.verification.list(identity))
        if isinstance(records, list):
            for item in records[:10]:
                did = item.get("id")
                if did:
                    capture(f"/api/learning/records/{did}", lambda d=did: records_svc.delegation(identity, d))

        capture("/api/learning/delayed-follow-ups", lambda: DelayedFollowUpService(state.learning).due_list(identity))
        capture("/api/materials/library", lambda: state.materials.library(identity))

        capture("/api/ai/provider", lambda: {"provider": state.conversations.provider_public(owner)})
        capture("/api/ai/providers", lambda: state.conversations.list_providers(owner))
        chats = capture("/api/ai/conversations", lambda: state.conversations.list_conversations(owner))
        capture("/api/model-config/global/default", lambda: state.model_control.get(owner, "global", "default"))
        capture("/api/ai/context?scope=independent", lambda: state.conversations.context_preview(owner, "independent", None))
        capture("/api/ai/context?scope=global", lambda: state.conversations.context_preview(owner, "global", None))

        from .routers import ai as ai_router
        capture("/api/ai/model-ability-specs", lambda: ai_router.model_ability_specs(identity=identity))

        if isinstance(chats, list):
            for chat in chats[:20]:
                cid = chat.get("id")
                if not cid:
                    continue
                detail = capture(f"/api/ai/conversations/{cid}", lambda c=cid: state.conversations.conversation_detail(owner, c))
                capture(f"/api/ai/conversations/{cid}/config", lambda c=cid: {"config": state.conversations.conversation_config_public(owner, c)})
                selection = capture(f"/api/conversation-state/conversation/{cid}", lambda c=cid: state.conversation_state.get(identity, "conversation", c))
                # Summary files change independently of database stamps. The native host
                # defers rooms with a checkpoint file to Python, including after an undo.
                if not (self.root / "runtime" / "compactions" / owner / f"{cid}.json").exists():
                    context_key = f"/api/ai/conversations/{cid}/context"
                    messages = (detail or {}).get("messages") or []
                    leaf = (selection or {}).get("leaf_id") or (messages[-1]["id"] if messages else None)
                    if leaf:
                        key = canonical_cache_key(context_key, urlencode({"leaf_id": leaf}))
                        capture(key, lambda c=cid, l=leaf: state.conversations.context_compaction.status(owner, c, l))
                    else:
                        capture(context_key, lambda c=cid: state.conversations.context_compaction.status(owner, c))
                capture(f"/api/model-config/conversation/{cid}", lambda c=cid: state.model_control.get(owner, "conversation", c))
                capture(f"/api/materials/conversation/{cid}", lambda c=cid: state.materials.list(identity, "conversation", c))

        if isinstance(hub, dict):
            for item in (hub.get("items") or [])[:10]:
                if item.get("kind") in ("independent", "task") and item.get("id"):
                    cid = item["id"]
                    capture(f"/api/learning/home/resume/{cid}", lambda c=cid: home_router.resolve(state, identity, c))

        capture("/api/diagnostics/settings", lambda: state.diagnostics.status(owner))
        capture("/api/generative-ui", lambda: state.conversations.generative_ui.get(owner))
        capture("/api/search/settings", lambda: state.search.get(owner))
        capture("/api/search/catalog", lambda: state.search.catalog())
        capture("/api/personas", lambda: state.personas.get(owner))
        capture("/api/adaptive-learning", lambda: state.adaptive_preferences.get(owner))
        capture("/api/material-ocr/settings", lambda: state.material_ocr.settings(owner))
        capture("/api/obsidian/connection", lambda: {"connection": state.obsidian.connection(owner)})
        capture(
            "/api/sync/status",
            lambda: state.sync_transport.status() if getattr(state, "sync_transport", None) is not None else {"enabled": False, "complete_sync_supported": False, "peers": []},
        )
        capture("/api/sync/conflicts", lambda: _sync_conflicts(state, owner))

        self.put_batch(owner, entries, replace=True)
        return len(entries)

    def schedule_refresh(self, app: Any, delay: float = 1.2) -> None:
        if self._closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._refresh_task is not None and not self._refresh_task.done():
            self._refresh_task.cancel()

        async def _run():
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                if not self._closed:
                    await asyncio.to_thread(self.refresh_from_app, app)
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.debug("Warm projection background refresh skipped", exc_info=True)

        self._refresh_task = loop.create_task(_run())


def _sync_conflicts(state: Any, owner: str) -> dict[str, Any]:
    runtime = getattr(state, "sync_capture", None)
    if runtime is None:
        return {"enabled": False, "items": []}
    from .sync_conflicts import KINDS
    with runtime.access():
        items = []
        for partition, store in runtime.stores.items():
            for row in store.db.fetchall(
                """SELECT h.kind,h.object_id,count(*) AS versions FROM sync_head h
                JOIN sync_object_owner o ON o.kind=h.kind AND o.object_id=h.object_id WHERE o.owner_id=?
                GROUP BY h.kind,h.object_id HAVING count(*)>1 ORDER BY h.kind,h.object_id""",
                (owner,),
            ):
                items.append({
                    "kind": row["kind"],
                    "object_id": row["object_id"],
                    "versions": row["versions"],
                    "partition": partition,
                    "resolvable": row["kind"] in KINDS,
                })
        return {"enabled": True, "items": items}
