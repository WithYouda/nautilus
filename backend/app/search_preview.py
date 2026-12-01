"""Fetch a bounded HTML head using the public IP verified for each connection."""
import asyncio
from collections import OrderedDict
from html.parser import HTMLParser
import ipaddress
import os
import socket
import time
from urllib.parse import urljoin

import httpx


class UnsafePage(ValueError):
    pass


_FAKE_IP_NETWORKS = (ipaddress.ip_network('198.18.0.0/15'), ipaddress.ip_network('2001:2::/48'))


def _public_ip(address):
    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not getattr(address, 'is_site_local', False)
            and not getattr(address, 'ipv4_mapped', None) and not getattr(address, 'sixtofour', None))


def _resolved_ip_ok(address):
    if _public_ip(address):
        return True
    allow_fake_ip = os.environ.get('NAUTILUS_ALLOW_FAKE_IP_PREVIEW', '1').strip().lower() not in {'0', 'false', 'no', 'off'}
    return allow_fake_ip and any(address in network for network in _FAKE_IP_NETWORKS)


def _url(value):
    if (not isinstance(value, str) or len(value) > 4096 or '\\' in value
            or any(ord(c) < 33 or ord(c) == 127 for c in value)):
        raise UnsafePage()
    try:
        url = httpx.URL(value)
        host = url.raw_host.decode('ascii').rstrip('.').lower()
        if (not host or '%' in host or url.scheme not in {'http', 'https'} or url.userinfo
                or url.port == 0 or host == 'localhost' or host.endswith(('.local', '.localhost', '.internal'))):
            raise UnsafePage()
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            try:
                numeric_host = socket.inet_aton(host)
            except OSError:
                numeric_host = None
            if numeric_host is not None or '.' not in host:
                raise UnsafePage()
        else:
            if not _public_ip(ip):
                raise UnsafePage()
        return url
    except (ValueError, httpx.InvalidURL, UnicodeError) as error:
        raise UnsafePage() from error


def fallback_icon(value):
    try:
        return str(_url(value).copy_with(raw_path=b'/favicon.ico', fragment=None))
    except UnsafePage:
        return None


async def _addresses(url):
    records = await asyncio.get_running_loop().getaddrinfo(
        url.raw_host.decode(), url.port or (443 if url.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(record[4][0]) for record in records]
    if not ips or not all(map(_resolved_ip_ok, ips)):
        raise UnsafePage()
    return sorted(ips, key=lambda ip: ip.version)


class HeadMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.done = False
        self.values = {}

    def handle_endtag(self, tag):
        if tag == 'head':
            self.done = True

    def handle_starttag(self, tag, attributes):
        if tag == 'body':
            self.done = True
        if self.done:
            return
        attrs = dict(attributes)
        if tag == 'meta':
            key = (attrs.get('property') or attrs.get('name') or '').lower()
            value = attrs.get('content')
        elif tag == 'link':
            rel = (attrs.get('rel') or '').lower().split()
            key = next((key for key in ('apple-touch-icon', 'icon') if key in rel), '')
            value = attrs.get('href')
        else:
            return
        if key in {'og:image', 'twitter:image', 'og:site_name', 'apple-touch-icon', 'icon'} and value:
            self.values.setdefault(key, value.strip())


_CACHE = OrderedDict()
_LIMIT = 48 * 1024
_TIMEOUT = 4.0
_HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'),
    'Accept': 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
    'Accept-Encoding': 'identity',
}


async def _fetch(url, result, transport):
    async with httpx.AsyncClient(transport=transport, trust_env=False, timeout=_TIMEOUT, headers=_HEADERS) as client:
        for _ in range(5):
            address = (await _addresses(url))[0]
            # Pin the verified IP while retaining the original HTTP host and TLS identity.
            pinned = url.copy_with(host=str(address))
            host = url.netloc.decode()
            client.cookies.clear()
            async with client.stream('GET', pinned, headers={'Host': host},
                                     extensions={'sni_hostname': url.raw_host.decode()}) as response:
                if response.is_redirect and response.headers.get('location'):
                    url = _url(urljoin(str(url), response.headers['location']))
                    continue
                content_type = response.headers.get('content-type', '').partition(';')[0].strip().lower()
                if (not response.is_success or content_type not in {'text/html', 'application/xhtml+xml'}
                        or response.headers.get('content-encoding', 'identity').lower() != 'identity'):
                    return
                data = bytearray()
                chunks = response.aiter_bytes(4096) if response.is_stream_consumed else response.aiter_raw()
                async for chunk in chunks:
                    data.extend(chunk[:_LIMIT-len(data)])
                    if len(data) == _LIMIT or b'</head>' in data.lower():
                        break
            head = HeadMetadata()
            try:
                head.feed(data.decode('utf-8', 'replace'))
            except (ValueError, AssertionError):
                return  # HTMLParser can reject malformed declarations in an upstream page.
            result['site_name'] = head.values.get('og:site_name', '')[:300] or None
            result['favicon_url'] = fallback_icon(str(url))
            for field, keys in [('thumbnail_url', ('og:image', 'twitter:image')),
                                ('favicon_url', ('apple-touch-icon', 'icon'))]:
                for key in keys:
                    if not head.values.get(key):
                        continue
                    try:
                        media = _url(urljoin(str(url), head.values[key]))
                        if media.raw_host != url.raw_host:
                            await _addresses(media)
                    except (UnsafePage, OSError, ValueError):
                        continue
                    result[field] = str(media)
                    break
            return


async def page_preview(value, *, transport=None):
    url = _url(value)
    result = {'url': value, 'favicon_url': fallback_icon(value), 'thumbnail_url': None, 'site_name': None}
    cached = _CACHE.get(value) if transport is None else None
    if cached and cached[0] > time.monotonic():
        _CACHE.move_to_end(value)
        return dict(cached[1])
    try:
        async with asyncio.timeout(_TIMEOUT):
            await _fetch(url, result, transport)
    except (httpx.HTTPError, TimeoutError, OSError):
        pass
    if transport is None:
        _CACHE[value] = time.monotonic() + 900, result
        if len(_CACHE) > 256:
            _CACHE.popitem(last=False)
    return dict(result)
