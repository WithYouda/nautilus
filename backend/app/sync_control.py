"""Local-host device controls over the existing binding and bilateral pairing.

Only the platform host injects launch metadata, quota, and fresh inventory.
Requests can approve a saved review; they cannot supply owner/workspace grants.
"""
from __future__ import annotations

import asyncio
from uuid import uuid4

from .sync_host import HostBinding
from .sync_pairing import Pairing
from .sync_registry import require_complete_support
from .sync_sidecar import Sidecar, SyncTransportService, local_identity_secret
from .sync_storage import SyncStorageError


def fail(code):
    raise SyncStorageError('sync_control_' + code)


class DeviceSyncControl:
    def __init__(self, app, *, launch_options, device_name, read_inventory, budget_bytes):
        self.app = app
        self.credentials = app.state.credentials
        self.binding = HostBinding(self.credentials)
        self.launch_options = launch_options
        self.device_name = device_name
        self.read_inventory = read_inventory
        self.budget_bytes = budget_bytes
        self.sidecar = self.manager = self.transport = None
        self.review = None
        self.lock = asyncio.Lock()
        self.closed = False
        self.error = None

    def _owner(self, identity):
        owners = [row[0] for row in self.app.state.database.fetchall('SELECT id FROM local_identity')]
        if owners != [identity['id']]:
            fail('owner_scope')
        return owners[0]

    def _budget(self):
        value = self.budget_bytes()
        if type(value) is not int:
            fail('budget_required')
        if value < 2:
            raise SyncStorageError('sync_transport_staging_budget')
        return value

    async def _admission(self):
        runtime = self.app.state.sync_capture
        if runtime is None:
            fail('binding_required')
        inventory = await self.read_inventory()
        with runtime.access():
            require_complete_support(runtime.databases['main'].connection,
                runtime.databases['learning'].connection, inventory)
        return inventory

    async def _publish(self, grants):
        if self.transport is not None:
            await self.transport.set_grants(grants)
        elif grants:
            fail('binding_required')
        else:
            await self.sidecar.request('peers', peers=[])

    async def _attach(self):
        if self.transport is not None:
            return
        from .sync_transport import TransportHost
        from .sync_exchange import Exchange
        runtime = self.app.state.sync_capture
        if runtime is None:
            return
        inventory = await self._admission()
        host = TransportHost(runtime, budget_bytes=self.budget_bytes, settings_inventory=inventory)
        host.device_id = self.sidecar.device_id
        self.sidecar.host = host
        exchange = Exchange(host, self.sidecar)
        self.transport = SyncTransportService(host, self.sidecar, exchange)
        self.app.state.sync_transport = self.transport
        exchange.start()

    async def _start(self):
        if self.closed:
            fail('closed')
        if self.manager is not None:
            if self.sidecar.process.returncode is not None:
                fail('transport_stopped')
            await self._attach()
            return
        options = self.launch_options()
        self.sidecar = Sidecar(**options)
        try:
            await self.sidecar.start(secret=local_identity_secret(self.credentials))
            await self._attach()
            self.manager = Pairing(self.credentials, self.sidecar, device_name=self.device_name,
                validate_admission=self._admission, publish_grants=self._publish)
            await self.manager.start()
            self.error = None
        except BaseException:
            await self._stop()
            raise

    async def resume(self):
        async with self.lock:
            if self.binding.load() is not None:
                try:
                    await self._start()
                except Exception as error:
                    self.error = str(error) if isinstance(error, SyncStorageError) else 'sync_control_start_failed'

    async def status(self, identity):
        self._owner(identity)
        binding = self.binding.load()
        state = (await self.manager.status()) if self.manager else dict(device_name=self.device_name,
            invitation=None, peers=[], pending=[], revocations_pending=0)
        transport = self.transport.status() if self.transport else {'peers': []}
        statuses = {peer['id']: peer for peer in transport['peers']}
        state['peers'] = [{**peer, 'connected': statuses.get(peer['id'], {}).get('connected', False),
            'error': peer.get('error') or statuses.get(peer['id'], {}).get('error')} for peer in state['peers']]
        # Remote owner/workspace mappings remain inside the trusted controller.
        state['pending'] = [{key: peer[key] for key in ('id', 'name', 'pairing_id', 'local_confirmed', 'error')}
                            for peer in state['pending']]
        stopped = self.manager is not None and (self.sidecar.process.returncode is not None or self.sidecar.writer.is_closing())
        return dict(available=True, bound=binding is not None, running=self.manager is not None and not stopped,
            error=self.error or ('sync_control_transport_stopped' if stopped else None), **state)

    async def _review(self, owner, peer=None):
        if self.binding.load() is not None:
            fail('already_bound')
        if peer:
            if len(peer['owners']) != 1:
                fail('owner_scope')
            workspace, mapped = peer['workspace_id'], peer['owners'][0]
        else:
            workspace, mapped = uuid4().hex, uuid4().hex
        review = await asyncio.to_thread(self.binding.review, self.app.state.materials,
            workspace_id=workspace, owner_mapping={owner: mapped})
        self.review = (review, peer)
        main = review.baseline['counts']['main']
        learning = review.baseline['counts']['learning']
        return dict(digest=review.digest, peer_name=peer['name'] if peer else None,
            conversations=main.get('conversation', 0) + learning.get('learning_question_discussion', 0),
            material_versions=learning.get('learning_task_material', 0),
            settings=review.settings['count'])

    async def _peer(self, peer_id, pairing_id):
        status = await self.manager.status()
        peer = next((p for p in status['pending'] if p['id'] == peer_id and p['pairing_id'] == pairing_id), None)
        if peer is None:
            fail('request_changed')
        return peer

    async def command(self, identity, action, **values):
        async with self.lock:
            owner = self._owner(identity)
            if self.closed:
                fail('closed')
            if action == 'review':
                await self.read_inventory()
                return {'review': await self._review(owner)}
            if action == 'cancel-review':
                self.review = None
                return {}
            if action == 'confirm-review':
                if self.review is None or values.get('digest') != self.review[0].digest:
                    fail('review_changed')
                review, peer = self.review
                # Quota/host readiness cannot silently pick defaults or enroll data.
                self._budget()
                await self._start()
                if peer:
                    current = await self._peer(peer['id'], peer['pairing_id'])
                    if (current['workspace_id'], current['owners']) != (peer['workspace_id'], peer['owners']):
                        fail('request_changed')
                await self.read_inventory()
                runtime = await asyncio.to_thread(self.binding.confirm, self.app.state.materials, review,
                    confirmed_digest=values['digest'])
                self.app.state.sync_capture = runtime
                self.review = None
                await self._attach()
                if peer:
                    await self.manager.confirm(peer['id'], peer['pairing_id'])
                else:
                    await self.manager.invite()
                return {}
            if action == 'retry':
                await self._stop()
                await self._start()
                return {}
            await self._start()
            if action == 'rename':
                await self.manager.rename(values['name'])
            elif action == 'invite':
                await self.manager.invite()
            elif action == 'join':
                await self.read_inventory()
                peer = await self.manager.join(values['code'])
                if self.binding.load() is None:
                    return {'review': await self._review(owner, peer)}
            elif action == 'confirm':
                if self.binding.load() is None:
                    peer = await self._peer(values['peer_id'], values['pairing_id'])
                    return {'review': await self._review(owner, peer)}
                await self.manager.confirm(values['peer_id'], values['pairing_id'])
            elif action == 'reject':
                await self.manager.reject(values['peer_id'], values['pairing_id'])
                self.review = None
            elif action == 'unpair':
                await self.manager.unpair(values['peer_id'], values['pairing_id'])
            else:
                fail('unknown_action')
            self.error = None
            return {}

    async def _stop(self):
        if self.manager:
            await self.manager.close()
        if self.transport:
            await self.transport.close()
        elif self.sidecar:
            await self.sidecar.close()
        self.manager = self.transport = self.sidecar = None
        self.app.state.sync_transport = None

    async def close(self):
        async with self.lock:
            self.closed = True
            self.review = None
            await self._stop()
