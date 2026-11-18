"""Balance snapshots and foreground-triggered refreshes for saved provider accounts."""
import asyncio
import hashlib
import json
import logging
import time
from urllib.parse import urlsplit

from .conversations import ConversationError
from .model_extras import get_balance_settings, query_balance

log = logging.getLogger(__name__)


class ProviderBalances:
    def __init__(self, chats, transport):
        self.chats = chats
        self.transport = transport
        self.locks = {}
        self.retry_at = {}
        self.tasks = set()

    def _binding(self, profile, settings):
        query = settings.model_dump(exclude={'interval_minutes', 'after_reply'})
        return hashlib.sha256(json.dumps([profile['base_url'], profile['credential_version'], query],
                                         sort_keys=True).encode()).hexdigest()

    def last(self, profile, settings):
        raw = self.chats.credentials.get('balance-last:' + profile['id'])
        if raw:
            saved = json.loads(raw)
            if saved['binding'] == self._binding(profile, settings):
                return saved['result']
        return None

    @staticmethod
    def supported(profile, settings):
        return bool(settings.url) and urlsplit(profile['base_url']).hostname != 'api.openai.com'

    def _wait(self, provider_id, settings, last):
        last_time = last['updated_at'] if last else 0
        due = max(last_time + settings.interval_minutes * 60, self.retry_at.get(provider_id, 0))
        return max(0, due - time.time())

    async def refresh(self, owner, provider_id, reason):
        async with self.locks.setdefault(provider_id, asyncio.Lock()):
            with self.chats._provider_lock:
                profile = self.chats._provider_by_id(owner, provider_id)
                settings = get_balance_settings(self.chats.credentials, profile)
                if not self.supported(profile, settings):
                    if reason == 'manual':
                        raise ConversationError('请先配置余额查询地址')
                    return
                if reason != 'manual' and not profile['enabled']:
                    return
                if reason == 'reply' and not settings.after_reply:
                    return
                if reason == 'timer' and (not settings.interval_minutes or
                        self._wait(provider_id, settings, self.last(profile, settings)) > 0):
                    return
                binding = self._binding(profile, settings)
                key = self.chats._read_key(profile['credential_key'])
            if reason == 'timer':
                self.retry_at[provider_id] = time.time() + 60
            if not key:
                raise ConversationError('请先保存提供方密钥')
            result = await query_balance(settings, key, transport=self.transport)
            with self.chats._provider_lock:
                current = self.chats._provider_by_id(owner, provider_id)
                if binding != self._binding(current, get_balance_settings(self.chats.credentials, current)):
                    raise ConversationError('提供方配置已变更，请重新查询')
                snapshot = {**result, 'updated_at': time.time()}
                self.chats.credentials.set('balance-last:' + provider_id, json.dumps({
                    'binding': binding, 'result': snapshot}))
                self.retry_at.pop(provider_id, None)
            return result

    async def _automatic(self, owner, provider_id, reason):
        try:
            await self.refresh(owner, provider_id, reason)
        except Exception:
            # A quota failure must never fail a committed answer or replace its last balance.
            log.debug('Automatic balance query did not complete')

    def after_reply(self, owner, provider_id):
        if provider_id:
            task = asyncio.create_task(self._automatic(owner, provider_id, 'reply'))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    def schedule(self, owner):
        with self.chats._provider_lock:
            profiles = self.chats.database.fetchall(
                'SELECT * FROM provider_profile WHERE identity_id=? AND enabled=1 AND deleted_at IS NULL', (owner,))
            waits = {}
            for profile in profiles:
                settings = get_balance_settings(self.chats.credentials, profile)
                if settings.interval_minutes and self.supported(profile, settings):
                    waits[profile['id']] = self._wait(profile['id'], settings, self.last(profile, settings))
            return waits

    async def tick(self, owner):
        due = [pid for pid, wait in self.schedule(owner).items() if not wait]
        if due:
            await asyncio.gather(*(self._automatic(owner, pid, 'timer') for pid in due))
        waits = self.schedule(owner).values()
        return {'next_seconds': min(waits, default=None), 'providers': due}

    async def shutdown(self):
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
