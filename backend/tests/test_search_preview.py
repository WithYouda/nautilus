import asyncio
import socket

import httpx
import pytest

from app.search_preview import page_preview
from test_ai_conversations import authorize


def test_preview_endpoint_checks_each_address_and_returns_public_head_metadata(client, monkeypatch):
    endpoint = '/api/search/page-preview'
    url = 'https://public.example/story'
    assert client.get(endpoint, params={'url': url}).status_code == 401
    authorize(client)
    connections = []

    async def resolve(loop, host, port, **kwargs):
        dns = {
            'public.example': ['2606:4700:4700::1111', '93.184.216.34'],
            'fakeip.example': ['2001:2::1a', '198.18.0.26'],
            'mixed.example': ['93.184.216.34', '192.168.0.1'],
            'loopback.example': ['127.0.0.1'], 'private.example': ['10.0.0.1'],
            'link-local.example': ['169.254.169.254'], 'lan.example': ['192.168.1.1'],
        }
        return [(socket.AF_INET6 if ':' in ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, port))
                for ip in dns[host]]

    def fetch(request):
        assert (request.url.host, request.headers['host']) in {
            ('93.184.216.34', 'public.example'),
            ('198.18.0.26', 'fakeip.example'),
        }
        assert request.extensions['sni_hostname'] == request.headers['host']
        assert request.headers['user-agent'].startswith('Mozilla/5.0')
        assert request.headers['accept'] == 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8'
        assert 'range' not in request.headers and request.extensions['timeout']['read'] == 4.0
        connections.append(request.url.path)
        if request.url.path == '/redirect':
            return httpx.Response(302, headers={'location': 'http://mixed.example/private'})
        if request.url.path == '/timeout':
            raise httpx.ReadTimeout('offline')
        content_type = 'application/xhtml+xml' if request.url.path == '/xhtml' else 'text/html'
        return httpx.Response(200, headers={'Content-Type': content_type + '; charset=UTF-8'}, text="""
            <head><meta name="twitter:image" content="/later"><meta property="og:image" content="art/preview.jpg">
            <link rel="icon" href="/site.ico"><meta property="og:site_name" content="Example"></head>
            <body><meta property="og:image" content="/wrong"></body>""")

    monkeypatch.setattr(asyncio.BaseEventLoop, 'getaddrinfo', resolve)
    client.app.state.search_preview_transport = httpx.MockTransport(fetch)
    assert client.get(endpoint, params={'url': url}).json() == {
        'url': url, 'favicon_url': 'https://public.example/site.ico',
        'thumbnail_url': 'https://public.example/art/preview.jpg', 'site_name': 'Example'}
    assert client.get(endpoint, params={'url': 'https://public.example/xhtml'}).json()['site_name'] == 'Example'
    assert client.get(endpoint, params={'url': 'https://fakeip.example/story'}).json() == {
        'url': 'https://fakeip.example/story', 'favicon_url': 'https://fakeip.example/site.ico',
        'thumbnail_url': 'https://fakeip.example/art/preview.jpg', 'site_name': 'Example'}
    monkeypatch.setenv('NAUTILUS_ALLOW_FAKE_IP_PREVIEW', '0')
    assert client.get(endpoint, params={'url': 'https://fakeip.example/story'}).status_code == 400
    monkeypatch.delenv('NAUTILUS_ALLOW_FAKE_IP_PREVIEW', raising=False)
    for host in ('127.0.0.1', '[::1]', '192.168.1.1', '169.254.0.1', '224.0.0.1',
                 '198.18.0.1', '[2001:2::1]', 'mixed.example', 'private.example', 'loopback.example',
                 'link-local.example', 'lan.example'):
        assert client.get(endpoint, params={'url': f'http://{host}/'}).status_code == 400
    assert client.get(endpoint, params={'url': 'https://public.example/redirect'}).status_code == 400
    timeout = 'https://public.example/timeout'
    assert client.get(endpoint, params={'url': timeout}).json() == {
        'url': timeout, 'thumbnail_url': None, 'favicon_url': 'https://public.example/favicon.ico', 'site_name': None}
    assert connections == ['/story', '/xhtml', '/story', '/redirect', '/timeout']


@pytest.mark.parametrize('prefix', [b'<head></head>', b' ' * (48 * 1024)])
async def test_stream_closes_at_head_end_or_size_limit(prefix):
    class Document(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield prefix
            pytest.fail('requested another chunk after reaching the preview limit')

        async def aclose(self):
            self.closed = True

    stream = Document()
    transport = httpx.MockTransport(lambda _: httpx.Response(200, headers={'content-type': 'text/html'}, stream=stream))
    result = await page_preview('https://93.184.216.34/page', transport=transport)
    assert stream.closed and result['thumbnail_url'] is None
