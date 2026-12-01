from io import BytesIO
from urllib.parse import quote

from PIL import Image
from test_ai_conversations import authorize, make_client


def test_model_scoped_hosted_tool_authority(tmp_path):
    with make_client(tmp_path, lambda request: (_ for _ in ()).throw(AssertionError('unexpected model call'))) as client:
        authorize(client)
        profile = client.post('/api/ai/providers', json={
            'display_name': '课堂', 'api_protocol': 'openai_responses', 'model': 'first',
            'model_ids': ['first', 'second'], 'base_url': 'https://study.example/v1',
            'api_key': 'fixture', 'is_default': True,
        }).json()['provider']
        first, second = [m['id'] for m in profile['models']]
        endpoint = '/api/ai/hosted-tools'
        one = {'provider_profile_id': profile['id'], 'provider_model_id': first}
        two = {**one, 'provider_model_id': second}
        assert client.get(endpoint, params=one).json()['image_model'] == ''
        assert client.put(endpoint, params=one, json={'image_generation': True, 'image_model': 'my-image'}).is_success
        assert client.get(endpoint, params=one).json()['image_generation']
        assert not client.get(endpoint, params=two).json()['image_generation']
        assert client.put(endpoint, params=one, json={'url_context': True}).is_client_error
        assert client.get(endpoint, params={**one, 'provider_profile_id': 'missing'}).is_client_error


def test_room_and_library_keep_saved_original_bytes(tmp_path):
    with make_client(tmp_path, lambda request: (_ for _ in ()).throw(AssertionError('unexpected model call'))) as client:
        authorize(client)
        room = client.post('/api/ai/conversations', json={'context_scope':'independent'}).json()['conversation']['id']
        file = BytesIO()
        Image.new('RGB',(18,10),'steelblue').save(file, format='PNG')
        data = file.getvalue()
        path = f'/api/materials/conversation/{room}/save-image'
        headers = {'content-type':'application/octet-stream','x-filename':quote('单摆（标注）.png')}
        def save(destination):
            result = client.post(path, params={'destination':destination}, content=data, headers=headers)
            assert result.is_success, result.text
            return result.json()
        saved = save('room')
        assert not saved['library']
        original = f'/api/materials/conversation/{room}/versions/{saved["id"]}/original'
        assert client.get(original).content == data
        library = save('library')
        assert library['library'] and library['id'] == saved['id']
        assert client.get(f'/api/materials/library/versions/{library["id"]}/image').content == data
        assert client.post(path, params={'destination':'room'}, content=b'bad file', headers=headers).is_client_error
        assert client.post(f'/api/materials/conversation/{room}/answer-image', json={'url':'https://example.com/unrelated.png'}).status_code == 404


def test_hosted_tools_require_chat_model(tmp_path):
    with make_client(tmp_path, lambda _: None) as client:
        authorize(client)
        names = ['first', 'gpt-image-1', 'DALL-E-3', 'text-embedding-3', 'custom-image', 'custom-embed']
        profile = client.post('/api/ai/providers', json={
            'display_name': '课堂', 'api_protocol': 'openai_responses', 'model': 'first',
            'model_ids': names, 'base_url': 'https://study.example/v1', 'api_key': 'fixture', 'is_default': True,
            'connection_settings': {'model_options': {
                name: {'name': name, 'type': kind, 'inputs': ['text'], 'outputs': ['text'], 'abilities': []}
                for name, kind in [('custom-image', 'image'), ('custom-embed', 'embedding')]}}
        }).json()['provider']
        for model in profile['models']:
            params = {'provider_profile_id': profile['id'], 'provider_model_id': model['id']}
            endpoint = '/api/ai/hosted-tools'
            available = client.get(endpoint, params=params).json()['available']
            if model['model_id'] == 'first':
                assert available == ['image_generation']
            else:
                assert available == []
                for tool in ('image_generation', 'url_context'):
                    assert client.put(endpoint, params=params, json={tool: True}).is_client_error
