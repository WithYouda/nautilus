"""One-shot native inventory requests, correlated without a browser API.

Only the trusted platform host can deliver a reply. Startup snapshots, expired
tokens and replies from a previous process do not satisfy a fresh request.
"""
from __future__ import annotations

import asyncio
import json
from uuid import uuid4

from .sync_inventory import collect_inventory
from .sync_storage import SyncStorageError


class InventoryRequests:
    def __init__(self,credentials,request_native,*,timeout_seconds=10):
        self.credentials=credentials;self.request_native=request_native
        self.timeout_seconds=timeout_seconds;self.pending={};self.closed=False

    async def read(self):
        if self.closed:raise SyncStorageError('sync_inventory_closed')
        token=uuid4().hex;future=asyncio.get_running_loop().create_future()
        self.pending[token]=future
        try:
            try:accepted=self.request_native(token)
            except Exception:raise SyncStorageError('sync_inventory_unavailable') from None
            if not accepted:raise SyncStorageError('sync_inventory_unavailable')
            try:return await asyncio.wait_for(asyncio.shield(future),self.timeout_seconds)
            except asyncio.TimeoutError:raise SyncStorageError('sync_inventory_timeout') from None
        finally:
            self.pending.pop(token,None)
            if not future.done():future.cancel()
            elif not future.cancelled():future.exception()

    def deliver(self,token,browser,android_drafts):
        future=self.pending.get(token)
        if self.closed or future is None or future.done():return False
        try:
            browser=json.loads(browser)
            if browser is None:
                future.set_exception(SyncStorageError('sync_inventory_unavailable'))
                return True
            value=collect_inventory(self.credentials,browser=browser,android_drafts=json.loads(android_drafts))
        except Exception:
            future.set_exception(SyncStorageError('sync_inventory_rejected'))
        else:future.set_result(value)
        return True

    def close(self):
        self.closed=True
        for future in list(self.pending.values()):
            if not future.done():future.set_exception(SyncStorageError('sync_inventory_closed'))
