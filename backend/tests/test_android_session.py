"""Native-only session handoff respects logout and closed/replaced host state."""
import importlib.util
import json
import threading
from http.cookies import SimpleCookie
from pathlib import Path

import pytest


source = Path(__file__).resolve().parents[2] / 'native/python-probe/app/src/main/python/local_runtime.py'
spec = importlib.util.spec_from_file_location('android_local_session_checks', source)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


def active_state(client):
    ready = threading.Event(); ready.set()
    return {'ready': ready, 'thread': threading.current_thread(), 'application': client.app,
            'settings': client.app.state.settings, 'origin': 'http://127.0.0.1:43753'}


def token(launch, name):
    cookie = SimpleCookie(); cookie.load(launch['cookie'])
    assert cookie[name]['httponly'] and cookie[name]['samesite'] == 'Strict'
    assert cookie[name]['path'] == '/'
    return cookie[name].value


def test_native_reentry_issues_new_session_without_reviving_logged_out_one(client, monkeypatch):
    state = active_state(client)
    monkeypatch.setattr(host, '_state', state)
    auth = client.app.state.auth
    name = state['settings'].cookie_name
    first = token(json.loads(host.reauthorize()), name)
    identity = auth.identity_for_session(first)
    assert identity is not None
    auth.revoke_session(first)
    assert auth.identity_for_session(first) is None
    second = token(json.loads(host.reauthorize()), name)
    assert second != first and auth.identity_for_session(second)['id'] == identity['id']
    assert auth.identity_for_session(first) is None


def test_native_reentry_rejects_stopping_or_replaced_host(client, monkeypatch):
    state = active_state(client)
    monkeypatch.setattr(host, '_state', state)
    state['stopping'] = True
    with pytest.raises(RuntimeError, match='暂时无法授权'):
        host.reauthorize()
    state.pop('stopping')
    monkeypatch.setattr(host, '_state', active_state(client))
    with pytest.raises(RuntimeError, match='暂时无法授权'):
        host._authorize_active(state)
