"""Android host for the existing business application and bundled shared UI.

The default host creates no model, demonstration data, or historical imports.
The check APK supplies its synthetic fixture through a private setup callback.
"""
import asyncio
import json
import logging
import socket
import threading
from pathlib import Path
from time import monotonic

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


def start(directory, web_root, configure=None):
    global _state
    with _lock:
        if _state is None or not _state['thread'].is_alive():
            _state = {'ready': threading.Event(), 'stage': 'imports'}
            _state['thread'] = threading.Thread(target=_run, args=(Path(directory).resolve(), Path(web_root).resolve(), _state, configure), daemon=True)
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
        session, _ = state['application'].state.auth.authorize(state['application'].state.auth.runtime_access_token)
        cookie = f"{state['settings'].cookie_name}={session}; Path=/; HttpOnly; SameSite=Strict"
        return json.dumps({'origin': state['origin'], 'cookie': cookie, 'notice': state.pop('notice', None)})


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


def restart_for_import(directory, web_root, token):
    from app.initial_import_control import PENDING
    marker = Path(directory).resolve() / PENDING
    if not marker.is_file() or json.loads(marker.read_text()).get('token') != str(token):
        raise RuntimeError('导入确认已失效。')
    stop()
    return start(directory, web_root)


def _mount_shared_interface(application, web_root):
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


def _run(directory, web_root, state, configure):
    try:
        try:
            asyncio.run(_serve(directory, web_root, state, configure))
        except BaseException:
            failed_stage = state['stage']
            state['stage'] = 'import rollback'
            from app.initial_import_workspace import rollback_initial_import_startup
            if not rollback_initial_import_startup(directory):
                state['stage'] = failed_stage
                raise
            state['notice'] = '导入未完成，原内容已保留。'
            asyncio.run(_serve(directory, web_root, state, configure))
    except BaseException as error:
        logging.getLogger(__name__).warning('Android host failed at %s (%s)', state['stage'], type(error).__name__)
        state['error'] = '本机业务启动失败。'
        state['ready'].set()


async def _serve(directory, web_root, state, configure):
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
    advance('workspace')
    try:
        imported = apply_pending_import(directory, credential_store_factory=_credential_type(), has_drafts=_has_import_drafts)
        if imported: state['notice'] = '学习数据已导入。'
    except Exception:
        rollback_initial_import_startup(directory)
        state['notice'] = '导入未完成，原内容已保留。'
    cleanup_import_staging(directory)
    root = active_workspace(directory)
    root.mkdir(exist_ok=True)
    advance('database')
    migrations = Path(app.__file__).parent / 'migrations'
    Database(root/'nautilus.sqlite3', migrations).close()
    from app.learning_production import upgrade_learning_database
    upgrade_learning_database(root/'learning.sqlite3', root/'backups/schema', authorized=True)
    settings = Settings(data_dir=root, database_path=root/'nautilus.sqlite3', migrations_dir=migrations,
                        runtime_token_path=root/'runtime/access-token', host='127.0.0.1', port=0,
                        session_ttl_seconds=28800, session_cookie_max_age_seconds=315360000,
                        cookie_secure=False, learning_database_path=root/'learning.sqlite3')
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
    python_executor = AndroidPyodideExecutor(web_root.parent / "pyodide")
    search_executor = AndroidSearchExecutor(web_root.parent / "search-runtime")
    from app.harness_stream import HarnessRuntime
    executable = jclass('com.nautilus.pythonprobe.LocalRuntimeService').harnessExecutable()
    bridge = web_root.parent / 'harness-core/bridge.mjs'
    if bool(executable) != bridge.is_file():
        raise RuntimeError('本机对话运行组件不完整')
    harness = None
    if executable:
        from app.android_artifact_checker import AndroidArtifactChecker
        context = jclass('com.nautilus.pythonprobe.LocalRuntimeService').runtimeContext()
        harness = HarnessRuntime(Path(str(executable)), bridge, AndroidArtifactChecker(context))
    advance('create-app')
    application = create_app(settings, credential_store_factory=AndroidCredentials, python_executor=python_executor,
                             harness_runtime=harness,
                             defer_http_routes=True,
                             sync_runtime_factory=resume_sync, obsidian_service_factory=AndroidObsidianService)
    # The native draft interface is limited to this local UI. Same-origin srcdoc
    # search suggestions keep their existing script-disabled sandbox.
    @application.middleware('http')
    async def page_frames(request, call_next):
        response = await call_next(request)
        if response.headers.get('content-type', '').startswith('text/html'):
            if request.url.path in ('/', '/index.html'):
                response.headers['Cache-Control'] = 'no-store'
            response.headers.append('Content-Security-Policy', "frame-src 'self'; object-src 'none'; frame-ancestors 'none'")
        return response
    _mount_shared_interface(application, web_root)
    advance('listen')
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    endpoint = root / 'runtime/local-port'
    saved_port = int(endpoint.read_text()) if endpoint.exists() else 0
    listener.bind(('127.0.0.1', saved_port))
    listener.listen()
    port = listener.getsockname()[1]
    endpoint.parent.mkdir(parents=True, exist_ok=True)
    endpoint.write_text(str(port))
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
    application.state.initial_import = InitialImportControl(application, directory,
        credential_store_factory=AndroidCredentials, has_drafts=_has_import_drafts)
    origin = f'http://127.0.0.1:{port}'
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
    finish_initial_import_startup(directory)
    advance('serving')
    state['ready'].set()
    try:
        await task
    finally:
        activity.cancel()
        await asyncio.gather(activity, return_exceptions=True)
        state['inventory_requests'].close()
        python_executor.close()
        search_executor.close()
        if cleanup:
            cleanup()
