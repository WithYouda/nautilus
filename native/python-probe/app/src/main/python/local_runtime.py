"""Android host for the existing business application and bundled shared UI.

The default host creates no model, demonstration data, or historical imports.
The check APK supplies its synthetic fixture through a private setup callback.
"""
import asyncio
import json
import logging
import os
import socket
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from uuid import uuid4

_state = None
_lock = threading.Lock()


def deliver_inventory(token, browser, android_drafts):
    with _lock:
        state=_state
        if state is None or state.get('stopping') or 'inventory_requests' not in state:return
        try:state['loop'].call_soon_threadsafe(state['inventory_requests'].deliver,str(token),str(browser),str(android_drafts))
        except RuntimeError:pass  # A late WebView reply cannot revive a closed host loop.


async def fresh_inventory():
    with _lock:
        state=_state
        if state is None or state.get('stopping') or 'inventory_requests' not in state:
            raise RuntimeError('本机界面暂时无法读取。')
        requests=state['inventory_requests']
    return await requests.read()


def accept_inventory(browser, android_drafts):
    from app.sync_inventory import collect_inventory
    from app.sync_registry import SyncRegistryError
    with _lock:
        state = _state
        if state is None or 'application' not in state or state.get('stopping'):
            return json.dumps({'ready': False})
        # Invalidate the previous snapshot before parsing a replacement. This
        # is startup evidence only; it never enables transport or authorizes a
        # workspace, and pairing must request another fresh inventory.
        state.pop('settings_inventory', None)
        state['inventory_ready'] = False
        try:
            inventory = collect_inventory(state['application'].state.credentials,
                browser=json.loads(browser), android_drafts=json.loads(android_drafts))
        except Exception as error:
            state['inventory_ready'] = False
            return json.dumps({'ready': False, 'error': error.code if isinstance(error,SyncRegistryError) else 'invalid_client_inventory'})
        state['settings_inventory'] = inventory
        state['inventory_ready'] = True
        control = getattr(state['application'].state, 'sync_control', None)
        if control is not None and not state.get('sync_resume_requested'):
            state['sync_resume_requested'] = True
            state['loop'].call_soon_threadsafe(lambda: asyncio.create_task(control.resume()))
        return json.dumps({'ready': True, 'keys': {key: len(items) for key, items in inventory.items()}})


def start(directory, web_root, configure=None, gateway_origin=None):
    global _state
    with _lock:
        if _state is None or not _state['thread'].is_alive():
            _state = {'ready': threading.Event(), 'stage': 'imports'}
            _state['thread'] = threading.Thread(
                target=_run,
                args=(Path(directory).resolve(), Path(web_root).resolve(), _state, configure, gateway_origin),
                daemon=True,
            )
            _state['thread'].start()
        state = _state
        if state.get('stopping'):
            raise RuntimeError('本机服务仍在停止。')
    if not state['ready'].wait(30):
        logging.getLogger(__name__).warning('Android startup still running at %s', state['stage'])
        # First installs and large data upgrades can exceed 30s. A caller can
        # retry the same host after the deadline without starting a second one.
        if not state['ready'].wait(90):
            raise RuntimeError('本机业务启动未完成。')
    if 'error' in state:
        raise RuntimeError(state['error'])
    started = monotonic()
    result = _authorize_active(state)
    state['record_time']('authorize', round((monotonic() - started) * 1000))
    return result


def reauthorize():
    """Called only by the private Android binder after an explicit local UI action."""
    with _lock:
        state = _state
    return _authorize_active(state)


def _authorize_active(state):
    # This private launch result goes only to the Java host's HttpOnly cookie
    # store. It is never placed in a page, log or verification report.
    with _lock:
        if (state is None or state is not _state or state.get('stopping') or 'error' in state
                or not state['ready'].is_set() or not state['thread'].is_alive()):
            raise RuntimeError('本机服务暂时无法授权。')
        session, identity = state['application'].state.auth.authorize(state['application'].state.auth.runtime_access_token)
        cookie = f"{state['settings'].cookie_name}={session}; Path=/; HttpOnly; SameSite=Strict"
        return json.dumps({
            'origin': state['origin'],
            'backend_port': state.get('backend_port', 0),
            'cookie': cookie,
            'profile_id': state.get('profile_id', 'default'),
            'owner_id': identity['id'],
            'notice': state.pop('notice', None),
        })


def record_native_balance(provider_id, binding, snapshot_json):
    """Persist a fast-path balance snapshot after Python takes over."""
    with _lock:
        state = _state
        if state is None or state.get('stopping') or 'application' not in state:
            return False
        application = state['application']
    try:
        chats = application.state.conversations
        owner = application.state.auth.ensure_local_identity()['id']
        snapshot = json.loads(str(snapshot_json))
        from app.model_extras import get_balance_settings
        with chats._provider_lock:
            profile = chats._provider_by_id(owner, str(provider_id))
            settings = get_balance_settings(chats.credentials, profile)
            if chats.balances._binding(profile, settings) != str(binding):
                return False
            existing = chats.balances.last(profile, settings)
            if existing and float(existing.get('updated_at', 0)) >= float(snapshot.get('updated_at', 0)):
                return True
            chats.credentials.set(
                'balance-last:' + str(provider_id),
                json.dumps({'binding': str(binding), 'result': snapshot}),
            )
        return True
    except Exception:
        return False


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _commit_native_run_on_app(application, payload):
    chats = application.state.conversations
    owner = application.state.auth.ensure_local_identity()['id']
    conv_id = str(payload['conversation_id'])
    client_msg_id = str(payload['client_message_id'])
    user_msg_id = str(payload['user_message_id'])
    assistant_msg_id = str(payload['assistant_message_id'])
    run_id = str(payload['run_id'])
    user_text = str(payload.get('user_content') or '')
    assistant_text = str(payload.get('assistant_content') or '')
    reasoning_text = str(payload.get('reasoning_content') or '')
    run_status = str(payload.get('status') or 'failed')
    if run_status not in {'succeeded', 'failed', 'canceled'}:
        run_status = 'failed'
    msg_status = 'complete' if run_status == 'succeeded' else run_status
    error_kind = payload.get('error_kind')
    error_message = payload.get('error_message')
    created_at = str(payload.get('created_at') or _utc_now())
    finished_at = str(payload.get('finished_at') or _utc_now())
    provider_id = str(payload.get('provider_profile_id') or '')
    provider_model_id = payload.get('provider_model_id')
    provider_kind = str(payload.get('provider_kind') or 'openai_compatible')
    model_name = str(payload.get('model') or '')
    parent_id = payload.get('parent_message_id')
    new_conv = bool(payload.get('new_conversation'))
    title_text = str(payload.get('conversation_title') or '').strip()
    if not title_text:
        flat = ' '.join(user_text.split())
        title_text = (flat[:59] + '…') if len(flat) > 60 else (flat or '新的讨论')

    with chats.database.transaction() as connection:
        existing_conv = connection.execute(
            'SELECT id, title_source FROM conversation WHERE id = ? AND identity_id = ? AND deleted_at IS NULL',
            (conv_id, owner),
        ).fetchone()
        if existing_conv is None:
            if not new_conv:
                return False
            connection.execute(
                """
                INSERT INTO conversation
                    (id, identity_id, title, conversation_kind, status, context_scope,
                     title_source, title_generation_status, title_revision, last_message_at, created_at, updated_at)
                VALUES (?, ?, ?, 'linear', 'active', 'independent', 'fallback', 'pending', 1, ?, ?, ?)
                """,
                (conv_id, owner, title_text, finished_at, created_at, finished_at),
            )
        dup = connection.execute(
            'SELECT id FROM message WHERE conversation_id = ? AND client_message_id = ?',
            (conv_id, client_msg_id),
        ).fetchone()
        if dup is not None:
            return True
        if existing_conv is not None and existing_conv['title_source'] == 'placeholder':
            connection.execute(
                """
                UPDATE conversation
                SET title = ?, title_source = 'fallback', title_revision = title_revision + 1, updated_at = ?
                WHERE id = ?
                """,
                (title_text, finished_at, conv_id),
            )
        profile = connection.execute(
            'SELECT id, display_name, config_version, credential_version FROM provider_profile WHERE id = ? AND identity_id = ?',
            (provider_id, owner),
        ).fetchone()
        config_version = int(profile['config_version']) if profile else 1
        cred_version = int(profile['credential_version']) if profile else 1
        provider_display = profile['display_name'] if profile else ''
        seq_row = connection.execute(
            'SELECT COALESCE(MAX(sequence), -1) + 1 AS next FROM message WHERE conversation_id = ?',
            (conv_id,),
        ).fetchone()
        next_seq = int(seq_row['next'])
        snapshot_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO context_snapshot
                (id, conversation_id, source_kind, task_id, goal_id, summary, payload, scope_kind, created_at)
            VALUES (?, ?, 'none', NULL, NULL, ?, '{}', 'independent', ?)
            """,
            (snapshot_id, conv_id, '本次请求没有关联学习上下文。', created_at),
        )
        connection.execute(
            """
            INSERT INTO message
                (id, conversation_id, role, content, sequence, status, client_message_id, created_at, updated_at)
            VALUES (?, ?, 'user', ?, ?, 'complete', ?, ?, ?)
            """,
            (user_msg_id, conv_id, user_text, next_seq, client_msg_id, created_at, created_at),
        )
        connection.execute(
            """
            INSERT INTO message
                (id, conversation_id, role, content, reasoning_content, sequence, status, client_message_id, created_at, updated_at)
            VALUES (?, ?, 'assistant', ?, ?, ?, ?, NULL, ?, ?)
            """,
            (assistant_msg_id, conv_id, assistant_text, reasoning_text, next_seq + 1, msg_status, created_at, finished_at),
        )
        config_snapshot = {
            'provider': {'id': provider_id, 'display_name': provider_display, 'kind': provider_kind},
            'model': {'id': provider_model_id, 'model_id': model_name, 'display_name': model_name},
            'credential': {'version': cred_version},
            'search_trace': {'mode': 'off', 'status': 'off', 'items': []},
            'reply': {
                'schema_version': 1,
                'question_id': user_msg_id,
                'question_version_id': user_msg_id,
                'parent_answer_id': parent_id,
                'retry_of': None,
                'requested_parent': parent_id,
                'edit_of': None,
            },
            'executor': {'kind': 'native_fast_path', 'adapter_version': 1},
        }
        connection.execute(
            """
            INSERT INTO ai_run
                (id, identity_id, conversation_id, workflow, status, provider_profile_id,
                 provider_kind, model, config_version, context_snapshot_id,
                 request_message_id, response_message_id, provider_model_id,
                 snapshot_schema_version, config_snapshot_json, credential_version,
                 error_kind, error_message, started_at, finished_at, created_at, updated_at)
            VALUES (?, ?, ?, 'tutor_chat', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id, owner, conv_id, run_status, provider_id or None,
                provider_kind, model_name, config_version, snapshot_id,
                user_msg_id, assistant_msg_id, provider_model_id,
                json.dumps(config_snapshot, ensure_ascii=False), cred_version,
                error_kind, error_message, created_at, finished_at, created_at, finished_at,
            ),
        )
        connection.execute(
            'UPDATE conversation SET last_message_at = ?, updated_at = ? WHERE id = ?',
            (finished_at, finished_at, conv_id),
        )
    warm = getattr(application.state, 'warm_projection', None)
    if warm is not None:
        warm.schedule_refresh(application, delay=0.4)
    return True


def commit_native_run(payload_json):
    """Durably commit a fast-path native AI run through Python's transaction/Sync V3 gate."""
    with _lock:
        state = _state
        if state is None or state.get('stopping') or 'application' not in state:
            return False
        application = state['application']
        root = state.get('root')
    try:
        payload = json.loads(str(payload_json))
        ok = _commit_native_run_on_app(application, payload)
        if ok and root is not None:
            journal = Path(root) / 'runtime' / 'pending-native-runs' / (str(payload['run_id']) + '.json')
            if journal.is_file():
                try:
                    journal.unlink()
                except OSError:
                    pass
        return ok
    except Exception:
        logging.getLogger(__name__).warning('Failed to commit native fast run', exc_info=True)
        return False


def _drain_pending_native_runs(application, root):
    pending_dir = Path(root) / 'runtime' / 'pending-native-runs'
    if not pending_dir.is_dir():
        return
    for item in sorted(pending_dir.glob('*.json')):
        try:
            payload = json.loads(item.read_text(encoding='utf-8'))
            if _commit_native_run_on_app(application, payload):
                item.unlink(missing_ok=True)
        except Exception:
            logging.getLogger(__name__).warning('Deferred pending native run %s', item.name)


def stop_generations(snapshot):
    from app.generation_activity import stop as stop_answers
    with _lock:
        state = _state
        if state is None or state.get('stopping') or 'application' not in state:
            return
    future = asyncio.run_coroutine_threadsafe(stop_answers(state['application'], str(snapshot)), state['loop'])
    future.result(timeout=10)


def stop():
    global _state
    with _lock:
        state = _state
        if state is None:
            return
        state['stopping'] = True
        if 'server' in state and not state['loop'].is_closed():
            if 'inventory_requests' in state:
                state['loop'].call_soon_threadsafe(state['inventory_requests'].close)
            state['loop'].call_soon_threadsafe(setattr, state['server'], 'should_exit', True)
    state['thread'].join(10)
    if state['thread'].is_alive():
        raise RuntimeError('本机服务仍在停止。')
    with _lock:
        if _state is state:_state = None


def _credential_type():
    from app.credentials import CredentialStore, CredentialError
    from cryptography.fernet import Fernet
    from java import jclass
    class AndroidCredentials(CredentialStore):
        # The native reader needs only two presentation preferences. Never give
        # it the credential key or the decrypted credential store.
        def enable_home_read(self, owner):
            with self._lock:
                self._home_owner = owner
                self._publish_home_preferences()

        def _persist(self, data):
            super()._persist(data)
            if getattr(self, '_home_owner', None):
                self._publish_home_preferences()

        def _publish_home_preferences(self):
            import hashlib
            from app.purge_storage import write_json
            try:
                if self.sync_settings is not None:
                    return
                data = self._load()
                if 'sync-v3-host-binding' in data:
                    return
                owner = self._home_owner
                saved = json.loads(data.get('learning-preferences:' + owner, '{}'))
                digest = hashlib.sha256(self.store_path.read_bytes() if self.store_path.exists() else b'').hexdigest()
                teacher = saved.get('teacher_display_name', '老师').strip() or '老师'
                zone = saved.get('statistics_timezone')
                value = {'owner': owner, 'digest': digest, 'teacher': teacher,
                         'zone': zone.strip() if zone is not None else None}
                path = self.credentials_dir.parent / 'home-preferences.json'
                encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
                if not path.exists() or path.read_bytes() != encoded:
                    write_json(path, value)
            except Exception:
                # A stale digest disables the optional native path. Its failure
                # must never roll back a saved preference or block authorization.
                pass

        def _load_fernet(self):
            if self._fernet is None:
                self._ensure_dir()
                try:
                    raw = bytes(jclass('com.nautilus.pythonprobe.LocalRuntimeService').credentialsKey(str(self.credentials_dir)))
                    self._fernet = Fernet(raw)
                except Exception as error:
                    raise CredentialError('无法读取本机受保护凭据。') from error
            return self._fernet
    return AndroidCredentials


def _has_import_drafts(owner):
    from java import jclass
    return bool(jclass('com.nautilus.pythonprobe.LocalRuntimeService').hasImportDrafts(owner))


def restart_for_import(directory, web_root, token, gateway_origin=None):
    from app.initial_import_control import PENDING
    marker = Path(directory).resolve() / PENDING
    if not marker.is_file() or json.loads(marker.read_text()).get('token') != str(token):
        raise RuntimeError('导入确认已失效。')
    stop()
    return start(directory, web_root, gateway_origin=gateway_origin)


def switch_profile(directory, web_root, profile_id, gateway_origin=None):
    """Trusted bridge consumes the target approved by the authenticated HTTP route."""
    directory = Path(directory).resolve()
    target = str(profile_id)
    with _lock:
        state = _state
        if state is None or state.get('stopping') or 'application' not in state:
            raise RuntimeError('用户切换已失效。')
        app_state = state['application'].state
        registry = app_state.profiles
        if registry.root != directory / 'business-workspace' or app_state.pending_profile_id != target:
            raise RuntimeError('用户切换已失效。')
        previous = app_state.profile_id
        app_state.pending_profile_id = None
        state['stopping'] = True
    stop()
    try:
        registry.select(target, previous=previous)
        return start(directory, web_root, gateway_origin=gateway_origin)
    except Exception:
        from app.profile_workspaces import active_profile_id
        stop()
        if active_profile_id(registry.root) == target:
            registry.select(previous, previous=target)
        # The gateway must attach even after rollback: the restored server
        # may have been assigned a different local port and session cookie.
        launch = json.loads(start(directory, web_root, gateway_origin=gateway_origin))
        launch['notice'] = '切换失败，已返回原用户。'
        return json.dumps(launch, ensure_ascii=False)


def _mount_shared_interface(application, web_root):
    if not (Path(web_root) / 'index.html').is_file():
        return
    from fastapi.staticfiles import StaticFiles
    from starlette.routing import Route

    static = StaticFiles(directory=web_root, html=True)
    # The embedded page and its startup assets need no API route matching.
    # Keep every other path on the existing router, including its static fallback.
    page_paths = ('/', '/index.html', '/favicon.svg', '/assets/{file:path}', '/home/{file:path}', '/model-icons/{file:path}')
    application.router.routes[:0] = [
        Route(path, static, methods=['GET', 'HEAD'], include_in_schema=False) for path in page_paths
    ]
    application.mount('/', static, name='shared-interface')


def _expected_migrations(migrations_dir):
    files = sorted(migrations_dir.glob('*.sql'))
    main = [p.stem for p in files if 1 <= int(p.name.split('_', 1)[0]) <= 10]
    learning = [p.stem for p in files if int(p.name.split('_', 1)[0]) >= 11]
    return main, learning


def _purge_or_restore_pending(root, db_name):
    purge_dir = root / 'runtime' / ('purge-' + db_name)
    if (purge_dir / 'sync-v3-restore' / 'intent.json').exists():
        return True
    if not purge_dir.is_dir():
        return False
    for receipt in purge_dir.glob('*.json'):
        if receipt.name == 'backups.json':
            continue
        try:
            if json.loads(receipt.read_text(encoding='utf-8')).get('status') != 'complete':
                return True
        except Exception:
            return True
    return False


def _can_skip_full_db_upgrade(root, migrations_dir, imported):
    if imported:
        return False
    main_path = root / 'nautilus.sqlite3'
    learning_path = root / 'learning.sqlite3'
    marker_path = root / 'runtime' / 'startup-verified.json'
    if not (main_path.is_file() and learning_path.is_file() and marker_path.is_file()):
        return False
    if _purge_or_restore_pending(root, 'nautilus.sqlite3') or _purge_or_restore_pending(root, 'learning.sqlite3'):
        return False
    try:
        marker = json.loads(marker_path.read_text(encoding='utf-8'))
        expected_main, expected_learning = _expected_migrations(migrations_dir)
        if marker.get('main') != expected_main or marker.get('learning') != expected_learning:
            return False
        for db_path, expected in ((main_path, expected_main), (learning_path, expected_learning)):
            conn = sqlite3.connect(db_path.as_uri() + '?mode=ro', uri=True)
            try:
                applied = [row[0] for row in conn.execute('SELECT version FROM schema_migrations ORDER BY version')]
            finally:
                conn.close()
            if applied != expected:
                return False
        return True
    except Exception:
        return False


def _write_startup_verified(root, migrations_dir):
    try:
        expected_main, expected_learning = _expected_migrations(migrations_dir)
        marker_path = root / 'runtime' / 'startup-verified.json'
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps({'main': expected_main, 'learning': expected_learning}, ensure_ascii=False),
            encoding='utf-8',
        )
    except Exception:
        pass


def _run(directory, web_root, state, configure, gateway_origin=None):
    try:
        try:
            asyncio.run(_serve(directory, web_root, state, configure, gateway_origin))
        except BaseException:
            failed_stage = state['stage']
            state['stage'] = 'import rollback'
            from app.initial_import_workspace import rollback_initial_import_startup
            if state.get('profile_id') != 'default' or not rollback_initial_import_startup(directory):
                state['stage'] = failed_stage
                raise
            state['notice'] = '导入未完成，原内容已保留。'
            asyncio.run(_serve(directory, web_root, state, configure, gateway_origin))
    except BaseException as error:
        logging.getLogger(__name__).warning('Android host failed at %s (%s)', state['stage'], type(error).__name__)
        state['error'] = '本机业务启动失败。'
        state['ready'].set()


async def _serve(directory, web_root, state, configure, gateway_origin=None):
    from java import jclass
    record_time = jclass('com.nautilus.pythonprobe.LocalRuntimeService').recordHostTime
    state['record_time'] = record_time
    state['stage'] = 'imports'
    started = monotonic()
    def advance(stage):
        nonlocal started
        now = monotonic()
        record_time(state['stage'], round((now - started) * 1000))
        state['stage'] = stage
        started = now
    import uvicorn
    advance('business-imports')
    from app.config import Settings
    from app.db import Database
    from app.main import create_app
    import app

    from app.initial_import_control import apply_pending_import, cleanup_import_staging
    from app.initial_import_workspace import active_workspace, finish_initial_import_startup, rollback_initial_import_startup
    from app.profile_workspaces import ProfileWorkspaces, active_profile_id, resolve_active_data_dir
    advance('workspace')
    registry_root = directory / 'business-workspace'
    profile_id = active_profile_id(registry_root)
    state['profile_id'] = profile_id
    try:
        imported = profile_id == 'default' and apply_pending_import(directory, credential_store_factory=_credential_type(), has_drafts=_has_import_drafts)
        if imported: state['notice'] = '学习数据已导入。'
    except Exception:
        rollback_initial_import_startup(directory)
        state['notice'] = '导入未完成，原内容已保留。'
        imported = False
    if profile_id == 'default':
        cleanup_import_staging(directory)
    default_root = active_workspace(directory)
    root = resolve_active_data_dir(registry_root, default_dir=default_root)
    if profile_id != 'default' and not all((root / name).is_file() for name in ('nautilus.sqlite3', 'learning.sqlite3')):
        raise RuntimeError('用户数据无法打开。')
    root.mkdir(exist_ok=True)
    state['root'] = root
    advance('database')
    migrations = Path(app.__file__).parent / 'migrations'
    if not _can_skip_full_db_upgrade(root, migrations, imported):
        Database(root/'nautilus.sqlite3', migrations).close()
        from app.learning_production import upgrade_learning_database
        upgrade_learning_database(root/'learning.sqlite3', root/'backups/schema', authorized=True)
        _write_startup_verified(root, migrations)
    default_settings = Settings(data_dir=default_root, database_path=default_root/'nautilus.sqlite3', migrations_dir=migrations,
                        runtime_token_path=default_root/'runtime/access-token', host='127.0.0.1', port=0,
                        session_ttl_seconds=28800, session_cookie_max_age_seconds=315360000,
                        cookie_secure=False, learning_database_path=default_root/'learning.sqlite3')
    registry = ProfileWorkspaces(default_settings, root=registry_root)
    settings = registry.settings(profile_id)
    advance('application')
    AndroidCredentials = _credential_type()
    def resume_sync(materials, gate, identity):
        from app.sync_host import HostBinding
        # Only a previously confirmed, protected binding can resume. A fresh
        # install stays unbound; missing authority for enrolled DBs is an error.
        return HostBinding(materials.conversations.credentials).resume(materials)
    from android_vault import AndroidObsidianService
    from app.pyodide_executor import AndroidPyodideExecutor
    from app.search_wasm_executor import AndroidSearchExecutor
    python_executor = AndroidPyodideExecutor(
        web_root.parent / "pyodide",
        prepare=lambda: jclass('com.nautilus.pythonprobe.LocalRuntimeService').ensurePyodideAssets(),
    )
    search_executor = AndroidSearchExecutor(web_root.parent / "search-runtime")
    from app.harness_stream import HarnessRuntime
    executable = jclass('com.nautilus.pythonprobe.LocalRuntimeService').harnessExecutable()
    bridge = web_root.parent / 'harness-core/bridge.mjs'
    if bool(executable) != bridge.is_file():
        raise RuntimeError('本机对话运行组件不完整')
    harness = None
    if executable:
        os.environ['NAUTILUS_ANDROID_WARM_HARNESS'] = '1'
        compile_cache = jclass('com.nautilus.pythonprobe.LocalRuntimeService').nodeCompileCacheDir()
        if compile_cache:
            os.environ['NODE_COMPILE_CACHE'] = str(compile_cache)
        from app.android_artifact_checker import AndroidArtifactChecker
        context = jclass('com.nautilus.pythonprobe.LocalRuntimeService').runtimeContext()
        harness = HarnessRuntime(Path(str(executable)), bridge, AndroidArtifactChecker(context))
    advance('create-app')
    application = create_app(settings, credential_store_factory=AndroidCredentials, python_executor=python_executor,
                             harness_runtime=harness,
                             defer_http_routes=True, profile_registry=registry,
                             profile_id=profile_id, profile_host='android',
                             sync_runtime_factory=resume_sync, obsidian_service_factory=AndroidObsidianService)
    from app.warm_projection import WarmProjection, canonical_cache_key, is_cacheable_path
    warm = WarmProjection(root, root/'nautilus.sqlite3', root/'learning.sqlite3', root/'runtime/credentials/secrets.enc')
    application.state.warm_projection = warm
    last_sync_gen = [None]
    # The native draft interface is limited to this local UI. Same-origin srcdoc
    # search suggestions keep their existing script-disabled sandbox.
    @application.middleware('http')
    async def page_frames(request, call_next):
        response = await call_next(request)
        if response.headers.get('content-type', '').startswith('text/html'):
            if request.url.path in ('/', '/index.html'):
                response.headers['Cache-Control'] = 'no-store'
            response.headers.append('Content-Security-Policy', "frame-src 'self'; object-src 'none'; frame-ancestors 'none'")
        path = request.url.path
        method = request.method
        if method == 'POST' and (path == '/api/auth/logout' or '/purge' in path or path == '/api/initial-import/confirm'):
            if response.status_code < 400:
                warm.clear()
        elif method in ('POST', 'PUT', 'PATCH', 'DELETE') and path.startswith('/api/') and response.status_code < 400:
            if path != '/api/ai/balance-tick' and not path.endswith('/display-timing'):
                warm.schedule_refresh(application, delay=1.2)
        elif method == 'GET' and path == '/api/sync/revision' and response.status_code == 200:
            runtime = getattr(application.state, 'sync_capture', None)
            if runtime is not None:
                try:
                    with runtime.access():
                        gens = tuple(
                            (name, store.db.fetchone('SELECT generation FROM sync_transport_notify WHERE singleton=1')[0])
                            for name, store in sorted(runtime.stores.items())
                        )
                    if last_sync_gen[0] is not None and gens != last_sync_gen[0]:
                        warm.schedule_refresh(application, delay=0.5)
                    last_sync_gen[0] = gens
                except Exception:
                    pass
        return response
    _mount_shared_interface(application, web_root)
    advance('listen')
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if gateway_origin:
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        origin = str(gateway_origin)
        state['backend_port'] = port
    else:
        endpoint = root / 'runtime/local-port'
        saved_port = int(endpoint.read_text()) if endpoint.exists() else 0
        listener.bind(('127.0.0.1', saved_port))
        listener.listen()
        port = listener.getsockname()[1]
        endpoint.parent.mkdir(parents=True, exist_ok=True)
        endpoint.write_text(str(port))
        origin = f'http://127.0.0.1:{port}'
        state['backend_port'] = port
    server = uvicorn.Server(uvicorn.Config(application, host='127.0.0.1', port=port,
        loop='asyncio', http='h11', ws='websockets-sansio', lifespan='on', access_log=False, log_level='warning'))
    state.update(server=server, loop=asyncio.get_running_loop(), application=application, settings=settings)
    advance('lifespan')
    task = asyncio.create_task(server.serve(sockets=[listener]))
    while not server.started and not task.done():
        await asyncio.sleep(0.02)
    if not server.started:
        await task
        raise RuntimeError('本机业务未启动。')
    advance('platform-services')
    application.state.search.script_executor = search_executor
    from app.sync_inventory_request import InventoryRequests
    state['inventory_requests']=InventoryRequests(application.state.credentials,
        lambda token:bool(jclass('com.nautilus.pythonprobe.LocalRuntimeService').requestInventory(token)))
    from app.sync_control import DeviceSyncControl
    import shutil
    application.state.sync_control = DeviceSyncControl(application,
        launch_options=lambda:json.loads(jclass('com.nautilus.pythonprobe.LocalRuntimeService').syncLaunchMetadata()),
        device_name=str(jclass('android.os.Build').MODEL), read_inventory=fresh_inventory,
        budget_bytes=lambda:shutil.disk_usage(directory).free // 2)
    from app.initial_import_control import InitialImportControl
    if profile_id == 'default':
        application.state.initial_import = InitialImportControl(application, directory,
            credential_store_factory=AndroidCredentials, has_drafts=_has_import_drafts)
    cleanup = await configure(application, settings, root, origin) if configure else None
    state.update(origin=origin)
    from app.generation_activity import watch as watch_answers
    activity = asyncio.create_task(watch_answers(application,
        lambda value:jclass('com.nautilus.pythonprobe.LocalRuntimeService').generationState(value)))
    clock = application.state.study_clock
    clock_owner = application.state.auth.ensure_local_identity()['id']
    application.state.credentials.enable_home_read(clock_owner)
    def clock_changed():
        # Read and deliver under one DB lock so concurrent pause/start cannot reorder alarms.
        clock.native_state(clock_owner, lambda snapshot:
            jclass('com.nautilus.pythonprobe.LocalRuntimeService').clockState(json.dumps(snapshot)))
    clock.on_change = clock_changed
    clock.expire()
    clock.notify_change()
    if profile_id == 'default':
        finish_initial_import_startup(directory)
    if imported:
        warm.clear()
    _drain_pending_native_runs(application, root)
    advance('serving')
    state['ready'].set()
    warm.schedule_refresh(application, delay=0.2)
    try:
        await task
    finally:
        warm.close()
        activity.cancel()
        await asyncio.gather(activity, return_exceptions=True)
        state['inventory_requests'].close()
        python_executor.close()
        search_executor.close()
        if cleanup:
            cleanup()
