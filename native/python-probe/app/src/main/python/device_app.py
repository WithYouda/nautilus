"""Synthetic setup for the independent check APK only."""
import threading
import httpx
import local_runtime


def start(directory, web_root):
    return local_runtime.start(directory, web_root, configure=_configure)


stop = local_runtime.stop


def accept_inventory(browser, android_drafts):
    # Only the independent synthetic check package records this count-only
    # receipt. The production module has no diagnostic-file side effect.
    result = local_runtime.accept_inventory(browser, android_drafts)
    if local_runtime._state and 'settings' in local_runtime._state:
        root = local_runtime._state['settings'].data_dir
        (root / 'runtime/client-inventory-check.json').write_text(result)
    return result


async def _configure(application, settings, root, origin):
    import probe_provider
    endpoint = root / 'runtime/model-port'
    saved_port = int(endpoint.read_text()) if endpoint.exists() else 0
    model_server = probe_provider.ThreadingHTTPServer(('127.0.0.1', saved_port), probe_provider.MockOpenAIHandler)
    endpoint.write_text(str(model_server.server_address[1]))
    threading.Thread(target=model_server.serve_forever, daemon=True).start()
    session, _ = application.state.auth.authorize(application.state.auth.runtime_access_token)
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
    def cleanup():
        model_server.shutdown()
        model_server.server_close()
    return cleanup
