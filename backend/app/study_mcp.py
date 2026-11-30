"""Streamable HTTP client for a learner's explicitly bound note operations."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
import ipaddress
import json
import logging
import re
from urllib.parse import urlsplit

import httpx

from .harness_model import StructuredToolError
from .study_mcp_schema import ROLES, admit


VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26')
MAX_BYTES = 256 * 1024
# httpx INFO logs the complete URL; HTTP transport debug logs can include
# session headers. Filter only requests in this MCP task's context.
_private_io = ContextVar('study_mcp_private_io', default=False)
for _name in ('httpx', 'httpcore.connection', 'httpcore.connection_pool', 'httpcore.http11', 'httpcore.http2',
              'httpcore.proxy', 'httpcore.socks'):
    logging.getLogger(_name).addFilter(lambda record: not _private_io.get())


def problem(message='笔记服务未返回可读取的回执。', unknown=False):
    return StructuredToolError('study_service_error', message, outcome_unknown=unknown)


def endpoint(value):
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
        if (not host or not value.isascii() or any(ord(ch) < 33 or ord(ch) == 127 for ch in value)
                or '\\' in value or url.username is not None or url.password is not None
                or url.query or url.fragment or (port is not None and not 0 < port < 65536)):
            raise ValueError()
        if url.scheme == 'https':
            return value
        if url.scheme == 'http' and (host == 'localhost' or ipaddress.ip_address(host).is_loopback):
            return value
    except (ValueError, AttributeError):
        pass
    raise problem('请输入可信服务的 HTTPS 地址，本机服务也可使用 HTTP。')


async def response_message(response, identifier, check):
    media = response.headers.get('content-type', '').split(';')[0].strip().lower()
    if media not in ('application/json', 'text/event-stream'):
        raise ValueError()
    data = bytearray()
    lines = []
    count = 0
    async for chunk in response.aiter_bytes():
        check()
        count += len(chunk)
        if count > MAX_BYTES:
            raise ValueError()
        data.extend(chunk)
        if media == 'text/event-stream':
            while b'\n' in data:
                index = data.index(b'\n')
                line = bytes(data[:index]).rstrip(b'\r')
                del data[:index + 1]
                if line.startswith(b'data:'):
                    lines.append(line[5:].lstrip(b' '))
                elif not line and lines:
                    payload = b'\n'.join(lines)
                    lines.clear()
                    if payload:
                        candidate = json.loads(payload)
                        if (isinstance(candidate, dict) and candidate.get('id') == identifier
                                and 'method' not in candidate):
                            return candidate
    if media == 'application/json':
        return json.loads(data)
    raise ValueError()


class Connection:
    def __init__(self, client, url, token, check):
        self.client, self.url, self.check = client, endpoint(url), check
        self.index = 0
        self.headers = {'Accept': 'application/json, text/event-stream'}
        if token:
            if not token.isascii() or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
                raise problem('笔记服务的访问凭据格式不正确。')
            self.headers['Authorization'] = 'Bearer ' + token

    async def post(self, method, params=None, *, notification=False, writing=False):
        self.check()
        self.index += 1
        payload = {'jsonrpc': '2.0', 'method': method}
        if params is not None:
            payload['params'] = params
        if not notification:
            payload['id'] = self.index
        try:
            async with self.client.stream('POST', self.url, headers=self.headers, json=payload) as response:
                if not response.is_success:
                    raise problem('笔记服务拒绝了请求。', unknown=writing and response.status_code >= 500)
                if notification:
                    if response.status_code != 202:
                        raise ValueError()
                    return
                body = await response_message(response, self.index, self.check)
                if (not isinstance(body, dict) or body.get('jsonrpc') != '2.0'
                        or type(body.get('id')) is not int or body['id'] != self.index
                        or 'method' in body):
                    raise ValueError()
                if 'error' in body:
                    raise problem('笔记服务报告调用失败。')
                result = body['result']
                if not isinstance(result, dict):
                    raise ValueError()
                if method == 'initialize' and 'mcp-session-id' in response.headers:
                    sid = response.headers['mcp-session-id']
                    if not re.fullmatch(r'[!-~]{1,4096}', sid):
                        raise ValueError()
                    self.headers['Mcp-Session-Id'] = sid
                return result
        except (httpx.HTTPError, TimeoutError, ValueError, KeyError, RecursionError):
            raise problem(unknown=writing) from None

    async def bindings(self):
        tools, cursors = {}, set()
        cursor = None
        for _ in range(16):
            result = await self.post('tools/list', {'cursor': cursor} if cursor else {})
            page = result.get('tools')
            if not isinstance(page, list) or len(page) > 1000:
                raise problem()
            for tool in page:
                if not isinstance(tool, dict) or not isinstance(tool.get('name'), str):
                    raise problem()
                name = tool['name']
                if name in tools:
                    raise problem()
                tools[name] = {role: schema for role in ROLES if (schema := admit(tool, role)) is not None}
            cursor = result.get('nextCursor')
            if cursor is None:
                return {name: roles for name, roles in tools.items() if roles}
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise problem()
            cursors.add(cursor)
        raise problem('笔记服务的工具目录过长。')


@asynccontextmanager
async def connect(url, token, transport=None, check=lambda: None):
    scope = _private_io.set(True)
    try:
        async with _session(url, token, transport, check) as connection:
            yield connection
    finally:
        _private_io.reset(scope)


@asynccontextmanager
async def _session(url, token, transport, check):
    async with httpx.AsyncClient(transport=transport, timeout=10, follow_redirects=False, trust_env=False) as client:
        conn = Connection(client, url, token, check)
        try:
            async with asyncio.timeout(20):
                hello = await conn.post('initialize', {'protocolVersion': VERSIONS[0], 'capabilities': {},
                                        'clientInfo': {'name': 'Nautilus', 'version': '1'}})
                version = hello.get('protocolVersion')
                caps, info = hello.get('capabilities'), hello.get('serverInfo')
                if (version not in VERSIONS or not isinstance(caps, dict) or not isinstance(caps.get('tools'), dict)
                        or not isinstance(info, dict) or not isinstance(info.get('name'), str)
                        or not isinstance(info.get('version'), str)):
                    raise problem('笔记服务不支持此工具协议。')
                conn.headers['MCP-Protocol-Version'] = version
                await conn.post('notifications/initialized', notification=True)
                yield conn
        except TimeoutError:
            # The caller distinguishes timeouts after a write was dispatched.
            raise problem('笔记服务响应超时。', unknown=getattr(conn, 'write_pending', False)) from None
        finally:
            if 'Mcp-Session-Id' in conn.headers:
                try:
                    async with asyncio.timeout(2):
                        async with client.stream('DELETE', conn.url, headers=conn.headers):
                            pass
                except (httpx.HTTPError, TimeoutError):
                    pass


async def run(url, token, transport, role, remote, schema, args, check):
    async with connect(url, token, transport, check) as conn:
        listing = await conn.bindings()
        if listing.get(remote, {}).get(role) != schema:
            raise problem('已选笔记工具发生变化，请重新配置。')
        conn.write_pending = role == 'create_note'
        result = await conn.post('tools/call', {'name': remote, 'arguments': args}, writing=conn.write_pending)
        content = result.get('content')
        if (not isinstance(content, list) or any(not isinstance(block, dict) for block in content)
                or type(result.get('isError', False)) is not bool):
            raise problem(unknown=conn.write_pending)
        text = '\n'.join(b['text'] for b in content if b.get('type') == 'text' and isinstance(b.get('text'), str))
        structured = result.get('structuredContent')
        if not text and isinstance(structured, dict):
            text = json.dumps(structured, ensure_ascii=False)
        if token:
            text = text.replace(token, '••••')
        text = text.replace(url, '笔记服务')
        if result.get('isError'):
            raise problem('笔记服务返回失败。' + text[:300])
        if not text and content:
            raise problem('笔记服务返回了不支持的内容。', unknown=conn.write_pending)
        return {'text': text[:16000], 'truncated': len(text) > 16000}
