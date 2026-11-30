"""An embedded host must dispatch the same protected API before and after first use."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest

from app import http_routes
from app.http_routes import HOME_REQUESTS
from app.main import create_app
from conftest import build_settings


def test_embedded_first_requests_and_discovery_match_eager_api(tmp_path):
    def requests(defer):
        settings = build_settings(tmp_path / ('embedded' if defer else 'eager'))
        app = create_app(settings, defer_http_routes=defer)
        with TestClient(app) as client:
            def send(item):
                method, path = item
                result = client.request(method, path)
                return result.status_code, result.headers.get('allow')

            with patch.object(http_routes, '_router', wraps=http_routes._router) as loaded:
                with ThreadPoolExecutor(4) as pool:
                    initial = list(pool.map(send, HOME_REQUESTS))
                if defer:
                    groups = {call.args[0] for call in loaded.call_args_list}
                    assert groups == set(HOME_REQUESTS.values())
                    assert 'ai' not in groups
            for item in [('GET', '/api/learning/coach/reminders'), ('GET', '/api/diagnostics/settings'),
                         ('GET', '/api/ai/provider'), ('POST', '/api/ai/balance-tick')]:
                assert send(item)[0] == 401
            with pytest.raises(WebSocketDisconnect) as closed:
                with client.websocket_connect('/api/ws/timers/synthetic'):
                    pass
            assert closed.value.code == 4401
            edge_cases = [send(item) for item in [
                ('GET', '/api/not-a-route'), ('DELETE', '/api/preferences'), ('HEAD', '/api/health'),
                ('GET', '/api/plans'), ('GET', '/api/ai/providers/synthetic/models'),
            ]]
            assert edge_cases[0][0] == 404
            assert edge_cases[1][0] == 405 and edge_cases[1][1]
            assert edge_cases[-1][0] == edge_cases[-2][0] == 401
            token = settings.runtime_token_path.read_text()
            assert client.post('/api/auth/authorize', json={'access_token': token}).status_code == 200
            hub = '/api/learning/home/conversation-hub'
            assert client.post(hub + '/categories', json={'name': '数学'}).is_success
            assert '数学' in [item['name'] for item in client.get(hub).json()['categories']]
            assert client.get('/api/learning/home/conversations').is_success
            assert client.get('/api/plans').status_code == 200
            assert client.get('/api/ai/provider').json() == {'provider': None}
            selection = {'provider_profile_id': None, 'provider_model_id': None}
            assert client.get('/api/ai/image-generation-model').json() == selection
            assert client.put('/api/ai/image-generation-model', json=selection).json() == selection
            assert client.post('/api/ai/balance-tick').json() == {'next_seconds': None, 'providers': []}
            return initial, edge_cases, app.url_path_for('timer_updates', task_id='synthetic'), client.get('/openapi.json').json()

    assert requests(True) == requests(False)
