"""Build a standard adapter request without DNS/network, then bind its bytes."""
import json
import httpx
from .search_adapters import search, scrape, SearchError


class Prepared(Exception):
    def __init__(self, request):
        self.request = request


async def prepared_request(run, params, *, fetch):
    async def capture(request):
        raise Prepared(request)
    def unreachable(request):
        raise AssertionError('Request preview must never reach a transport')
    try:
        await (scrape if fetch else search)(run.service['kind'], params, run.common, run.service['options'],
            transport=httpx.MockTransport(unreachable), before_request=capture)
    except Prepared as ready:
        return ready.request
    except SearchError:
        return None
    return None


def request_key(request):
    return json.dumps([request.method, str(request.url), sorted(request.headers.multi_items()),
                       request.content.hex(), str(request.extensions.get('sni_hostname', ''))], ensure_ascii=False)


def matches_request(expected, actual, kind):
    if request_key(expected) == request_key(actual):
        return True
    if kind != 'bing':
        return False
    # Bing's own HTTPS regional redirect, same query/path and no new payload.
    # Cookies are created only by this adapter's isolated Bing request chain.
    hosts = {'www.bing.com', 'cn.bing.com', 'bing.com'}
    if actual.url.host not in hosts or actual.url.scheme != 'https' or actual.url.port not in {None, 443}:
        return False
    if (actual.url.path != expected.url.path or sorted(actual.url.params.multi_items()) != sorted(expected.url.params.multi_items())
            or actual.url.userinfo or actual.method != expected.method or actual.content != expected.content):
        return False
    drop = {'host', 'cookie'}
    return ([(k,v) for k,v in actual.headers.multi_items() if k not in drop] ==
            [(k,v) for k,v in expected.headers.multi_items() if k not in drop]
            and actual.extensions.get('sni_hostname') == expected.extensions.get('sni_hostname'))
