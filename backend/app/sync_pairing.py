"""Bilateral V3 pairing authority; no legacy pairing or content import.

The controller supplies admission validation (fresh inventory + bound host)
and grant publication. Pending invitations/confirmations expire in memory;
only two confirmed sides become a protected durable grant.
"""
from __future__ import annotations

import asyncio
import base64
from copy import deepcopy
import hmac
import ipaddress
import re
import secrets
import time
from uuid import uuid4

from .sync_canonical import encode,parse
from .sync_host import HostBinding
from .sync_storage import SyncStorageError
from .sync_transport import Grant

KEY='sync-v3-pairings'
TTL=600
LIMIT=128  # Same maximum as the Rust content transport's grant list.
LAN=tuple(ipaddress.ip_network(s) for s in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','127.0.0.0/8','169.254.0.0/16','::1/128','fc00::/7','fe80::/10'))


def fail(code):raise SyncStorageError('sync_pairing_'+code)


def exact(value,fields):
    if type(value) is not dict or set(value)!=set(fields.split()):fail('invalid_metadata')


def identifier(value):
    if type(value) is not str or not value.strip() or len(value.encode())>256:fail('invalid_metadata')
    return value


def address(value):
    exact(value,'id addrs')
    if type(value['id']) is not str or not re.fullmatch('[a-f0-9]{64}',value['id']):fail('invalid_metadata')
    if type(value['addrs']) is not list or len(value['addrs'])>16:fail('invalid_metadata')
    for transport in value['addrs']:
        exact(transport,'Ip')
        raw=transport['Ip']
        if type(raw) is not str:fail('invalid_metadata')
        try:
            if raw.startswith('['):ip,port=raw[1:].split(']:')
            else:ip,port=raw.rsplit(':',1)
            ip=ipaddress.ip_address(ip)
            if not port.isdecimal() or not 1<=int(port)<=65535 or not any(ip in network for network in LAN):fail('lan_required')
        except ValueError:fail('invalid_metadata')
    return value


def scope(workspace,owners):
    identifier(workspace)
    if type(owners) is not list or not owners:fail('invalid_metadata')
    for owner in owners:identifier(owner)
    if len(set(owners))!=len(owners):fail('invalid_metadata')
    return workspace,sorted(owners)


def peer(value):
    exact(value,'id name address pairing_id workspace_id owners')
    identifier(value['name']);identifier(value['pairing_id'])
    if address(value['address'])['id']!=value['id']:fail('identity_mismatch')
    scope(value['workspace_id'],value['owners'])
    return deepcopy(value)


def grants(peers,blocked=()):
    return [Grant(p['id'],p['address'],p['pairing_id'],p['workspace_id'],frozenset(p['owners']),True,True)
            for p in peers if p['id'] not in blocked]


class Pairing:
    def __init__(self,credentials,sidecar,*,device_name,validate_admission,publish_grants):
        self.credentials=credentials;self.sidecar=sidecar;self.binding=HostBinding(credentials)
        self.validate_admission=validate_admission;self.publish_grants=publish_grants
        self.lock=asyncio.Lock();self.wake=asyncio.Event();self.pending={};self.errors={};self.blocked=set()
        self.invitation=None;self.stopped=False;self.task=None;self.handler=self.handle
        self.revocation_cursor=0
        self.config=self._load(identifier(device_name))

    def _load(self,name):
        raw=self.credentials.get(KEY)
        if raw is None:return dict(schema=1,device_id=self.sidecar.device_id,name=name,peers=[],revocations=[])
        try:
            value=parse(raw.encode());exact(value,'schema device_id name peers revocations')
            if type(value['schema']) is not int or value['schema']!=1 or value['device_id']!=self.sidecar.device_id:fail('identity_mismatch')
            identifier(value['name'])
            for field in ('peers','revocations'):
                if type(value[field]) is not list or field=='peers' and len(value[field])>LIMIT:fail('invalid_metadata')
                seen=set()
                for item in value[field]:
                    p=peer(item);self._require_scope(p)
                    if p['id'] in seen or p['id']==self.sidecar.device_id:fail('invalid_metadata')
                    seen.add(p['id'])
            return value
        except (ValueError,TypeError,KeyError):fail('invalid_metadata')

    def _scope(self):
        value=self.binding.load()
        if value is None:return None
        if value['phase']!='active' or value['device_id']!=self.sidecar.device_id:fail('binding_required')
        return value['workspace_id'],sorted(value['owner_mapping'].values())

    def _require_scope(self,p):
        current=self._scope()
        if current is None or current!=scope(p['workspace_id'],p['owners']):fail('workspace_mismatch')

    def _save(self,next_config):
        self.credentials.set(KEY,encode(next_config).decode())
        self.config=next_config

    def _prune(self):
        now=time.monotonic()
        if self.invitation and self.invitation[1]<=now:self.invitation=None
        self.pending={key:value for key,value in self.pending.items() if value['expires']>now}

    def _live(self):
        if self.stopped:fail('closed')

    async def start(self):
        async with self.lock:
            self._live()
            if self.task is not None:fail('already_started')
            # Never reuse already-installed transport authority during startup.
            await self.publish_grants([])
            self._live()
            if self.config['peers']:
                await self.validate_admission()
                self._live()
                await self.publish_grants(grants(self.config['peers']))
            self._live()
            self.sidecar.pairing_handler=self.handler
            self.task=asyncio.create_task(self._run())

    async def rename(self,name):
        async with self.lock:
            self._live();self._save({**self.config,'name':identifier(name).strip()})

    async def invite(self):
        async with self.lock:
            self._live()
            self._prune()
            if self._scope() is None:fail('binding_required')
            await self.validate_admission()
            self._live()
            self._save(self.config)
            await self.sidecar.pairing_listen(True)
            self._live()
            self.invitation=(secrets.token_hex(32),time.monotonic()+TTL)
            self.wake.set()
            return self._code()

    def _code(self):
        if self.invitation is None:return None
        value=dict(protocol=3,address=self.sidecar.address,secret=self.invitation[0])
        return 'nautilus3:'+base64.urlsafe_b64encode(encode(value)).decode().rstrip('=')

    async def join(self,code):
        if type(code) is not str or len(code)>96*1024:fail('invalid_code')
        code=code.strip()
        if not code.startswith('nautilus3:'):fail('incompatible_code')
        try:
            raw=code[len('nautilus3:'):]
            invitation=parse(base64.b64decode(raw+'='*((-len(raw))%4),altchars=b'-_',validate=True))
            exact(invitation,'protocol address secret')
            if type(invitation['protocol']) is not int or invitation['protocol']!=3:fail('incompatible_code')
            remote=address(invitation['address']);secret=invitation['secret']
            if type(secret) is not str or not re.fullmatch('[a-f0-9]{64}',secret):fail('invalid_code')
        except (ValueError,TypeError):fail('invalid_code')
        async with self.lock:
            self._live()
            self._prune()
            if remote['id']==self.sidecar.device_id:fail('same_device')
            if any(p['id']==remote['id'] for p in self.config['peers']):fail('already_paired')
            if len(self.pending)>=LIMIT:fail('pending_limit')
            name=self.config['name']
        reply=await self.sidecar.pairing_exchange(remote,dict(type='hello',secret=secret,name=name,address=self.sidecar.address))
        if reply.get('type')=='error':fail('request_rejected')
        exact(reply,'type name address pairing_id workspace_id owners')
        p=peer(dict(id=remote['id'],**{k:v for k,v in reply.items() if k!='type'}))
        async with self.lock:
            self._prune()
            current=self._scope()
            if current is not None and current!=scope(p['workspace_id'],p['owners']):fail('workspace_mismatch')
            if self.stopped or any(item['id']==p['id'] for item in self.config['peers']):fail('request_changed')
            await self.sidecar.pairing_listen(True)
            self._live()
            self.pending[p['id']]=dict(peer=p,local=False,remote=False,expires=time.monotonic()+TTL)
            self.wake.set()
            return deepcopy(p)

    async def confirm(self,peer_id,pairing_id):
        async with self.lock:
            self._live()
            if peer_id in self.blocked:fail('revocation_pending')
            self._prune();pending=self.pending.get(peer_id)
            if not pending or pending['peer']['pairing_id']!=pairing_id:fail('request_changed')
            self._require_scope(pending['peer'])
            await self.validate_admission()
            self._live()
            if pending['expires']<=time.monotonic():fail('request_changed')
            pending['local']=True
            if pending['remote']:await self._promote(peer_id)
            self.wake.set()
        await self._confirm_remote(peer_id,pairing_id)

    async def _promote(self,peer_id):
        self._live()
        pending=self.pending[peer_id];p=pending['peer']
        if pending['expires']<=time.monotonic():fail('request_changed')
        if not pending['local'] or not pending['remote']:fail('both_confirmations_required')
        self._require_scope(p)
        await self.validate_admission()
        self._live()
        self._require_scope(p)
        if pending['expires']<=time.monotonic():fail('request_changed')
        if len(self.config['peers'])>=LIMIT:fail('peer_limit')
        next_config={**self.config,'peers':[v for v in self.config['peers'] if v['id']!=peer_id]+[p],
                     'revocations':[v for v in self.config['revocations'] if v['id']!=peer_id]}
        self._save(next_config)
        self.pending.pop(peer_id,None);self.blocked.discard(peer_id)
        await self.publish_grants(grants(self.config['peers'],self.blocked))
        self.errors.pop(peer_id,None)

    async def _confirm_remote(self,peer_id,pairing_id):
        async with self.lock:
            if self.stopped:return
            pending=self.pending.get(peer_id)
            if peer_id in self.blocked:return
            if pending and pending['local'] and pending['peer']['pairing_id']==pairing_id:p=deepcopy(pending['peer'])
            else:p=deepcopy(next((v for v in self.config['peers'] if v['id']==peer_id and v['pairing_id']==pairing_id),None))
            if p is None:return
        try:
            result=await self.sidecar.pairing_exchange(p['address'],dict(type='confirm',pairing_id=pairing_id,workspace_id=p['workspace_id'],owners=p['owners']))
            if result.get('type')!='confirm' or result.get('pairing_id')!=pairing_id or (result.get('workspace_id'),result.get('owners'))!=(p['workspace_id'],p['owners']):fail('request_rejected')
            if result['confirmed']:
                async with self.lock:
                    if self.stopped:return
                    self._prune()
                    current=self.pending.get(peer_id)
                    if current and current['local'] and current['peer']==p:
                        current['remote']=True;await self._promote(peer_id)
        except Exception:self.errors[peer_id]='confirmation_incomplete'

    async def reject(self,peer_id,pairing_id):
        active=False;revoke=False
        async with self.lock:
            self._live()
            pending=self.pending.get(peer_id)
            if pending is None:
                active=any(p['id']==peer_id and p['pairing_id']==pairing_id for p in self.config['peers'])
                if not active:fail('request_changed')
            else:
                if pending['peer']['pairing_id']!=pairing_id:fail('request_changed')
                p=pending['peer'];revoke=pending['local'] or peer_id in self.blocked
                if revoke:
                    # The remote side may already have acted on our earlier
                    # confirmation. Persist withdrawal even if it is offline.
                    self.blocked.add(peer_id);pending['local']=False
                    self._save({**self.config,'revocations':[v for v in self.config['revocations'] if v['id']!=peer_id]+[p]})
                    self.blocked.discard(peer_id);self.wake.set()
                self.pending.pop(peer_id)
        if active:return await self.unpair(peer_id,pairing_id)
        if revoke:return await self._revoke_remote(deepcopy(p))
        try:await self.sidecar.pairing_exchange(p['address'],dict(type='reject',pairing_id=pairing_id))
        except Exception:pass

    async def unpair(self,peer_id,pairing_id):
        async with self.lock:
            self._live()
            p=next((v for v in self.config['peers'] if v['id']==peer_id and v['pairing_id']==pairing_id),None)
            if p is None:fail('pairing_changed')
            self.blocked.add(peer_id)
            await self.publish_grants(grants(self.config['peers'],self.blocked))
            self._save({**self.config,'peers':[v for v in self.config['peers'] if v['id']!=peer_id],
                        'revocations':[v for v in self.config['revocations'] if v['id']!=peer_id]+[p]})
            self.blocked.discard(peer_id)
            self.pending.pop(peer_id,None);self.wake.set()
        await self._revoke_remote(deepcopy(p))

    async def _revoke_remote(self,p):
        try:
            result=await self.sidecar.pairing_exchange(p['address'],dict(type='revoke',pairing_id=p['pairing_id']))
            if result.get('type')!='ok':return
            async with self.lock:
                self._save({**self.config,'revocations':[v for v in self.config['revocations'] if v!=p]})
        except Exception:pass

    async def handle(self,peer_id,request):
        async with self.lock:
            self._prune()
            if self.stopped:fail('closed')
            kind=request.get('type')
            if kind=='hello':
                exact(request,'type secret name address')
                if address(request['address'])['id']!=peer_id:fail('identity_mismatch')
                identifier(request['name'])
                if not self.invitation or type(request['secret']) is not str or not hmac.compare_digest(request['secret'],self.invitation[0]):fail('invalid_code')
                if any(p['id']==peer_id for p in self.config['peers']):fail('already_paired')
                current=self._scope()
                if current is None:fail('binding_required')
                if len(self.pending)>=LIMIT:fail('pending_limit')
                self.invitation=None
                p=dict(id=peer_id,name=request['name'],address=request['address'],pairing_id=uuid4().hex,workspace_id=current[0],owners=current[1])
                self.pending[peer_id]=dict(peer=p,local=False,remote=False,expires=time.monotonic()+TTL)
                self.wake.set()
                return dict(type='hello',name=self.config['name'],address=self.sidecar.address,pairing_id=p['pairing_id'],workspace_id=p['workspace_id'],owners=p['owners'])
            if kind=='confirm':
                if peer_id in self.blocked:fail('revocation_pending')
                exact(request,'type pairing_id workspace_id owners')
                p=next((v for v in self.config['peers'] if v['id']==peer_id and v['pairing_id']==request['pairing_id']),None)
                pending=self.pending.get(peer_id) if p is None else None
                if p is None:
                    if not pending or pending['peer']['pairing_id']!=request['pairing_id']:fail('request_changed')
                    p=pending['peer']
                if (request['workspace_id'],request['owners'])!=(p['workspace_id'],p['owners']):fail('workspace_mismatch')
                confirmed=pending is None
                if pending is not None:
                    pending['remote']=True;confirmed=pending['local']
                    if confirmed:await self._promote(peer_id)
                return dict(type='confirm',pairing_id=p['pairing_id'],workspace_id=p['workspace_id'],owners=p['owners'],confirmed=confirmed)
            if kind in {'reject','revoke'}:
                exact(request,'type pairing_id')
                p=next((v for v in self.config['peers'] if v['id']==peer_id and v['pairing_id']==request['pairing_id']),None)
                if p is not None:
                    self.blocked.add(peer_id)
                    await self.publish_grants(grants(self.config['peers'],self.blocked))
                    self._save({**self.config,'peers':[v for v in self.config['peers'] if v!=p]})
                    self.blocked.discard(peer_id)
                pending=self.pending.get(peer_id)
                if pending and pending['peer']['pairing_id']==request['pairing_id']:self.pending.pop(peer_id)
                return dict(type='ok')
            fail('invalid_metadata')

    async def status(self):
        async with self.lock:
            self._prune()
            return dict(device_name=self.config['name'],invitation=self._code(),
                peers=[dict(id=p['id'],name=p['name'],pairing_id=p['pairing_id'],save_failed=p['id'] in self.blocked,error=self.errors.get(p['id'])) for p in self.config['peers']],
                pending=[dict(**deepcopy(p['peer']),local_confirmed=p['local'],error=self.errors.get(p['peer']['id'])) for p in self.pending.values()],
                revocations_pending=len(self.config['revocations']))

    async def _run(self):
        while not self.stopped:
            async with self.lock:
                self._prune();self.wake.clear()
                pending=[(p['peer']['id'],p['peer']['pairing_id']) for p in self.pending.values() if p['local']]
                history=self.config['revocations'];size=len(history)
                revoked=[deepcopy(history[(self.revocation_cursor+i)%size]) for i in range(min(8,size))]
                self.revocation_cursor=(self.revocation_cursor+len(revoked))%max(size,1)
                waiting=bool(self.pending or history or self.invitation)
            await asyncio.gather(*(self._confirm_remote(*p) for p in pending),*(self._revoke_remote(p) for p in revoked))
            try:await asyncio.wait_for(self.wake.wait(),3 if waiting else None)
            except asyncio.TimeoutError:pass

    async def close(self):
        if self.stopped:return
        self.stopped=True;self.wake.set()
        async with self.lock:
            self.pending.clear();self.invitation=None
        if self.sidecar.pairing_handler is self.handler:self.sidecar.pairing_handler=None
        if self.task:
            self.task.cancel();await asyncio.gather(self.task,return_exceptions=True)
        try:await self.sidecar.pairing_listen(False)
        except (SyncStorageError,ConnectionError,asyncio.TimeoutError):pass
