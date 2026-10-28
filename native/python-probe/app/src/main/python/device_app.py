"""Check-only host for the unchanged business app and bundled React UI.

All storage is the check APK's synthetic workspace. No computer service, old
pairing, model credential or historical database is read by this module.
"""
import asyncio
import json
import socket
import threading
from pathlib import Path

_state = None
_lock = threading.Lock()


def start(directory, web_root):
    global _state
    with _lock:
        if _state is None:
            _state = {'ready': threading.Event()}
            threading.Thread(target=_run, args=(Path(directory).resolve(), Path(web_root).resolve(), _state), daemon=True).start()
        state = _state
    if not state['ready'].wait(30):
        raise RuntimeError('本机业务启动未完成。')
    if 'error' in state:
        raise RuntimeError(state['error'])
    # This private launch result goes only to the Java host's HttpOnly cookie
    # store. It is never placed in a page, log or verification report.
    return json.dumps({'origin': state['origin'], 'cookie': state['cookie']})


def _run(directory, web_root, state):
    try:
        asyncio.run(_serve(directory, web_root, state))
    except BaseException as error:
        state['error'] = type(error).__name__ + ': ' + str(error)
        state['ready'].set()


async def _serve(directory, web_root, state):
    import httpx
    import uvicorn
    from fastapi.staticfiles import StaticFiles
    from app.config import Settings
    from app.db import Database
    from app.learning_storage import open_learning_database
    from app.main import create_app
    import app
    import probe_provider

    root = directory / 'business-workspace'
    root.mkdir(exist_ok=True)
    migrations = Path(app.__file__).parent / 'migrations'
    Database(root/'nautilus.sqlite3', migrations).close()
    open_learning_database(root/'learning.sqlite3').close()
    settings = Settings(data_dir=root, database_path=root/'nautilus.sqlite3', migrations_dir=migrations,
                        runtime_token_path=root/'runtime/access-token', host='127.0.0.1', port=0,
                        session_ttl_seconds=28800, session_cookie_max_age_seconds=315360000,
                        cookie_secure=False, learning_database_path=root/'learning.sqlite3')
    # Reuse the existing synthetic provider inside this Android process. The
    # business app uses its real HTTP/SSE client, with no computer endpoint.
    model_endpoint = root / 'runtime/model-port'
    model_port = int(model_endpoint.read_text()) if model_endpoint.exists() else 0
    model_server = probe_provider.ThreadingHTTPServer(('127.0.0.1', model_port), probe_provider.MockOpenAIHandler)
    model_endpoint.parent.mkdir(parents=True, exist_ok=True)
    model_endpoint.write_text(str(model_server.server_address[1]))
    threading.Thread(target=model_server.serve_forever, daemon=True).start()
    application = create_app(settings)
    application.mount('/', StaticFiles(directory=web_root, html=True), name='shared-interface')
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
    task = asyncio.create_task(server.serve(sockets=[listener]))
    while not server.started and not task.done():
        await asyncio.sleep(0.02)
    if not server.started:
        await task
        raise RuntimeError('本机业务未启动。')
    session, identity = application.state.auth.authorize(application.state.auth.runtime_access_token)
    origin = f'http://127.0.0.1:{port}'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url=origin,
            cookies={settings.cookie_name: session}) as client:
        current = (await client.get('/api/ai/provider')).json()['provider']
        if current is None:
            response = await client.put('/api/ai/provider', json={
                'display_name': '本机验证模型', 'base_url': f'http://127.0.0.1:{model_server.server_address[1]}/v1',
                'model': 'mock-success', 'api_key': 'synthetic-android-probe-key',
                'enabled': True, 'request_timeout_seconds': 20})
            response.raise_for_status()
            current = response.json()['provider']
            model = current.get('default_model_id') or current['default_model']['id']
            check = await client.post(f"/api/ai/providers/{current['id']}/models/{model}/teaching-support/check")
            check.raise_for_status()
        # A real API update supplies an observable, persistent value to the UI.
        preferences = (await client.get('/api/preferences')).json()
        if preferences['teacher_display_name'] == '老师':
            preferences['teacher_display_name'] = '本机老师'
            saved = await client.put('/api/preferences', json=preferences)
            saved.raise_for_status()
    state.update(origin=origin, cookie=f'{settings.cookie_name}={session}; Path=/; HttpOnly; SameSite=Strict')
    state['ready'].set()
    await task
