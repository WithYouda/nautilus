"""Bind standard search requests to the chosen adapter; approve custom script HTTP per call.

Pending payloads live only in the running process. They never create a second
private-data archive; restart/cancellation invalidates them rather than resuming
an old authorization.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

import httpx

from .search_adapters import SearchError


class OutboundCanceled(asyncio.CancelledError):
    pass


class OutboundDenied(SearchError):
    def __init__(self):
        super().__init__('用户拒绝了这次外发；请使用现有资料回答，说明本次未检索，不要换词或换服务绕过拒绝。', 'outbound_denied')


class ApprovalError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def validate_public_query(value):
    if value is not None and not isinstance(value, str):
        raise SearchError('检索词格式不正确', 'invalid_query')
    return (value or '').strip()


class ProviderLease:
    """An approval wait must not occupy one of the four active provider slots."""
    def __init__(self, semaphore):
        self.semaphore = semaphore
        self.held = False

    async def __aenter__(self):
        await self.semaphore.acquire()
        self.held = True
        return self

    async def __aexit__(self, *args):
        if self.held:
            self.semaphore.release()
            self.held = False

    def release(self):
        if self.held:
            self.semaphore.release()
            self.held = False

    async def reacquire(self):
        if not self.held:
            await self.semaphore.acquire()
            self.held = True


@dataclass
class Pending:
    owner: str
    kind: str
    scope_id: str
    view: dict
    future: asyncio.Future
    active: object


class OutboundApprovals:
    def __init__(self):
        self.pending: dict[str, Pending] = {}

    def list(self, owner, kind, scope_id):
        result = []
        for item in list(self.pending.values()):
            if (item.owner, item.kind, item.scope_id) != (owner, kind, scope_id):
                continue
            if not item.active():
                item.future.cancel()
            elif not item.future.done():
                result.append(copy.deepcopy(item.view))
        return result

    def decide(self, owner, request_id, digest, decision):
        item = self.pending.get(request_id)
        if item is None or item.owner != owner:
            raise ApprovalError('这次外发请求已失效，请读取最新状态。')
        if decision not in {'approve', 'deny', 'cancel'}:
            raise ApprovalError('外发决定不支持。', 422)
        if (item.future.done() or not item.active()
                or not isinstance(digest, str) or not hmac.compare_digest(item.view['digest'], digest)):
            raise ApprovalError('这次外发请求已变化或结束，请读取最新状态。')
        item.future.set_result(decision)
        return {'status': decision}

    async def wait(self, owner, kind, scope_id, view, active):
        if not active():
            raise asyncio.CancelledError()
        request_id = str(uuid4())
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = Pending(owner, kind, scope_id, {'id': request_id, **view}, future, active)
        try:
            decision = await future
            if not active():
                raise asyncio.CancelledError()
            if decision == 'cancel':
                raise OutboundCanceled()
            if decision == 'deny':
                raise OutboundDenied()
        finally:
            self.pending.pop(request_id, None)

    def close(self):
        for item in self.pending.values():
            item.future.cancel()
        self.pending.clear()


def _request_view(request, secrets):
    # Never display configured API credentials. All content-bearing headers,
    # full recipient URL and body remain reviewable, including Custom JS fetch.
    def clean(value):
        for secret in sorted((s for s in secrets if isinstance(s, str) and s), key=len, reverse=True):
            value = value.replace(secret, '[凭据已隐藏]')
        return value
    hidden = {'authorization', 'proxy-authorization', 'cookie', 'x-api-key', 'api-key', 'x-subscription-token'}
    headers = {key: '[凭据已隐藏]' if key.lower() in hidden else clean(value)
               for key, value in request.headers.items()}
    return dict(method=request.method, url=clean(str(request.url)), headers=headers,
                body=clean(request.content.decode('utf-8', errors='replace')))


class RunOutbound:
    def __init__(self, approvals, *, owner, kind, scope_id, run_id, active,
                 public_query=None, timeout=None, lease=None):
        self.approvals = approvals
        self.owner, self.kind, self.scope_id, self.run_id = owner, kind, scope_id, run_id
        self.active = active
        self.public_query = validate_public_query(public_query)
        self.timeout, self.lease = timeout, lease
        self.denied = False

    @asynccontextmanager
    async def waiting(self):
        remaining = None
        if self.timeout is not None and self.timeout.when() is not None:
            remaining = max(0, self.timeout.when() - asyncio.get_running_loop().time())
            self.timeout.reschedule(None)
        if self.lease:
            self.lease.release()
        try:
            yield
            if self.lease:
                await self.lease.reacquire()
        finally:
            if self.timeout is not None and remaining is not None:
                self.timeout.reschedule(asyncio.get_running_loop().time() + remaining)

    def hook(self, run, params, *, fetch, call_id):
        from .outbound_request import prepared_request, matches_request, request_key
        expected = None
        secrets = [value for key, value in run.service['options'].items()
                   if key in {'api_key', 'password'}]

        async def before_request(request: httpx.Request):
            nonlocal expected
            if not self.active():
                raise asyncio.CancelledError()
            if self.denied:
                raise OutboundDenied()
            if run.service['kind'] != 'custom_js':
                if expected is None:
                    expected = await prepared_request(run, params, fetch=fetch)
                if not self.active():
                    raise asyncio.CancelledError()
                if expected is None or not matches_request(expected, request, run.service['kind']):
                    raise SearchError('实际搜索请求与所选服务或参数不一致，已阻止发送。', 'outbound_changed')
                return
            # A custom script constructs its own requests; approval binds the actual bytes.
            raw = json.dumps({'run_id': self.run_id, 'call_id': call_id,
                              'service_id': run.service['id'], 'request': request_key(request)}, sort_keys=True)
            view = {**_request_view(request, secrets), 'digest': hashlib.sha256(raw.encode()).hexdigest(),
                    'run_id': self.run_id, 'call_id': call_id, 'service_name': run.service['name'],
                    'query': None,
                    'reason': '自定义脚本生成了网络请求，请确认接收方和内容。'}
            fingerprint = request_key(request)
            try:
                async with self.waiting():
                    await self.approvals.wait(self.owner, self.kind, self.scope_id, view, self.active)
            except OutboundDenied:
                self.denied = True
                raise
            if not self.active():
                raise asyncio.CancelledError()
            if request_key(request) != fingerprint:
                raise SearchError('请求内容已变化，请重新发起。', 'outbound_changed')
        return before_request
