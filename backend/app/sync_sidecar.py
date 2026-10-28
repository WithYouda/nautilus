"""Authenticated local IPC to the child-only Rust V3 transport."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
from pathlib import Path
import socket
import stat
import struct
import tempfile

from .sync_canonical import encode,parse
from .sync_storage import SyncStorageError

IPC_MAX=8*1024*1024
KEY='sync-v3-transport-identity'


def local_identity_secret(credentials):
    with credentials._lock:
        value=credentials.get(KEY)
        if value is None:
            raw=os.urandom(32);credentials.set(KEY,base64.b64encode(raw).decode())
            return raw
        try:raw=base64.b64decode(value,validate=True)
        except (ValueError,TypeError):raise SyncStorageError('sync_sidecar_identity_invalid') from None
        if len(raw)!=32:raise SyncStorageError('sync_sidecar_identity_invalid')
        return raw


class Sidecar:
    def __init__(self,executable,host=None,*,installed_sha256=None,ipc_parent=None,pairing_handler=None):
        self.executable=Path(executable).resolve();self.host=host
        self.pairing_handler=pairing_handler
        # Only a trusted native host supplies this digest, read from its own
        # package-manager-installed APK. It is never a peer or UI parameter.
        self.installed_sha256=installed_sha256
        self.ipc_parent=None if ipc_parent is None else Path(ipc_parent).resolve()
        self.process=None;self.writer=None;self.reader_task=None;self.pending={};self.tasks=set()
        self.counter=0;self.write_lock=asyncio.Lock();self.spawned=asyncio.Event()
        self.request_slots=asyncio.Semaphore(8);self.incoming_slots=asyncio.Semaphore(8)
        self.closed=False

    async def start(self,*,secret,port=0):
        metadata=self.executable.stat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode&0o022:
            raise SyncStorageError('sync_sidecar_executable_permissions')
        if self.installed_sha256 is None:
            if metadata.st_uid!=os.getuid():raise SyncStorageError('sync_sidecar_executable_permissions')
        else:
            # Package files and their directory must be read-only to the app;
            # a digest alone is insufficient for a replaceable executable.
            if os.access(self.executable,os.W_OK) or os.access(self.executable.parent,os.W_OK):
                raise SyncStorageError('sync_sidecar_executable_permissions')
            if type(self.installed_sha256) is not str or len(self.installed_sha256)!=64:
                raise SyncStorageError('sync_sidecar_executable_digest')
            with self.executable.open('rb') as source:
                digest=hashlib.file_digest(source,'sha256').hexdigest()
            if not hmac.compare_digest(digest,self.installed_sha256):
                raise SyncStorageError('sync_sidecar_executable_digest')
        if type(secret) is not bytes or len(secret)!=32:raise SyncStorageError('sync_sidecar_identity_invalid')
        if self.ipc_parent is not None:
            parent=self.ipc_parent.stat()
            if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.getuid() or parent.st_mode&0o077:
                raise SyncStorageError('sync_sidecar_ipc_permissions')
        self.directory=tempfile.TemporaryDirectory(prefix='s-',dir=self.ipc_parent)
        path=Path(self.directory.name)/'s';self.connected=asyncio.get_running_loop().create_future()
        try:
            if len(os.fsencode(path))>=108:raise SyncStorageError('sync_sidecar_ipc_path_limit')
            self.server=await asyncio.start_unix_server(self._accept,path=str(path),limit=IPC_MAX+4)
            os.chmod(path,0o600)
            self.process=await asyncio.create_subprocess_exec(str(self.executable),'--ipc',str(path),'--host-pid',str(os.getpid()),stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            self.spawned.set()
            await asyncio.wait_for(asyncio.shield(self.connected),10)
            result=await self.request('configure',secret=list(secret),port=port,peers=[] if self.host is None else [g.transport() for g in self.host.grants.values()])
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
            expected=Ed25519PrivateKey.from_private_bytes(secret).public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()
            if result['device_id']!=expected or self.host is not None and result['device_id']!=self.host.purges.ledger.device_id:
                raise SyncStorageError('sync_sidecar_host_identity_mismatch')
            self.device_id=result['device_id'];self.address=result['address']
            if self.host is not None:self.host.device_id=self.device_id
            return result
        except BaseException:
            await self.close();raise

    async def _accept(self,reader,writer):
        await self.spawned.wait()
        credential=writer.get_extra_info('socket').getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize('3i'))
        pid,uid,_=struct.unpack('3i',credential)
        if self.closed or self.process is None or self.process.returncode is not None or pid!=self.process.pid or uid!=os.getuid() or self.writer is not None:
            writer.close();await writer.wait_closed();return
        self.writer=writer
        self.reader_task=asyncio.create_task(self._read(reader))
        if not self.connected.done():self.connected.set_result(True)

    async def _send(self,message):
        data=encode(message)
        if not 0<len(data)<=IPC_MAX:raise SyncStorageError('sync_sidecar_message_limit')
        async with self.write_lock:
            if self.writer is None or self.writer.is_closing():raise SyncStorageError('sync_sidecar_closed')
            self.writer.write(len(data).to_bytes(4,'big')+data)
            await asyncio.wait_for(self.writer.drain(),20)

    async def request(self,operation,**values):
        async with self.request_slots:
            self.counter+=1;key=str(self.counter);future=asyncio.get_running_loop().create_future();self.pending[key]=future
            try:
                await self._send(dict(op=operation,id=key,**values))
                message=await asyncio.wait_for(asyncio.shield(future),25)
                if not message.get('ok'):
                    code=message.get('error','failed')
                    if type(code) is not str or not code.replace('_','').isalnum():code='failed'
                    raise SyncStorageError('sync_sidecar_'+code)
                return message['result']
            finally:
                self.pending.pop(key,None)
                if not future.done():future.cancel()

    async def _read(self,reader):
        try:
            while True:
                size=int.from_bytes(await reader.readexactly(4),'big')
                if not 0<size<=IPC_MAX:raise SyncStorageError('sync_sidecar_message_limit')
                message=parse(await asyncio.wait_for(reader.readexactly(size),20))
                event=message.get('event')
                if event in {'request','pair_request'}:
                    await self.incoming_slots.acquire()
                    task=asyncio.create_task(self._incoming_pair(message) if event=='pair_request' else self._incoming(message));self.tasks.add(task)
                    task.add_done_callback(self.tasks.discard)
                elif event=='closed' and self.host is not None:self.host.closed(message['peer_id'],message['connection_id'])
                elif event=='connected':pass # Authentication alone grants no content session.
                else:
                    future=self.pending.get(message.get('id'))
                    if future is not None and not future.done():future.set_result(message)
        except (asyncio.IncompleteReadError,ConnectionError,ValueError,SyncStorageError,asyncio.TimeoutError):
            for future in list(self.pending.values()):
                if not future.done():future.set_exception(SyncStorageError('sync_sidecar_closed'))
        finally:
            if self.host is not None:self.host.sessions.clear()
            if self.writer:self.writer.close()
            if not self.closed and self.host is not None:
                for peer in self.host.grants:
                    self.host.errors[peer]='transport_closed'
                    if self.host.changed:self.host.changed(peer)

    async def _incoming(self,message):
        try:
            try:
                if self.host is None:raise SyncStorageError('sync_business_host_required')
                raw=None if message['raw'] is None else base64.b64decode(message['raw'],validate=True)
                if raw is not None and len(raw)>256*1024:raise SyncStorageError('sync_sidecar_chunk_limit')
                frames,raw=await asyncio.to_thread(self.host.handle,message['peer_id'],message['connection_id'],message['frames'],raw)
            except Exception as error:
                code=str(error) if isinstance(error,SyncStorageError) else 'sync_host_failed'
                if not code.replace('_','').isalnum():code='sync_host_failed'
                frames,raw=[{'type':'error','data':{'code':code}}],None
            await self._send(dict(op='reply',request_id=message['request_id'],frames=frames,raw=None if raw is None else base64.b64encode(raw).decode()))
        except (SyncStorageError,ConnectionError,asyncio.TimeoutError):pass
        finally:self.incoming_slots.release()

    async def _incoming_pair(self,message):
        try:
            if self.pairing_handler is None:
                reply={'type':'error','code':'pairing_disabled'}
            else:
                try:reply=await self.pairing_handler(message['peer_id'],message['request'])
                except Exception:reply={'type':'error','code':'pairing_rejected'}
            await self._send(dict(op='pair_reply',request_id=message['request_id'],reply=reply))
        except (SyncStorageError,ConnectionError,asyncio.TimeoutError):pass
        finally:self.incoming_slots.release()

    async def pairing_listen(self,enabled):return await self.request('pair_listen',enabled=enabled)
    async def pairing_exchange(self,address,request):return await self.request('pair_exchange',address=address,request=request)

    async def set_grants(self,grants):
        if self.host is None:raise SyncStorageError('sync_business_host_required')
        # Host authority is revoked first, even if the child is unreachable.
        self.host.set_grants(grants)
        await self.request('peers',peers=[g.transport() for g in grants])

    async def disconnect(self,peer):
        # A deliberate retry reset must not turn its own close event into an
        # unbounded immediate-retry loop; genuine remote closes still wake us.
        self.host.sessions={key:value for key,value in self.host.sessions.items() if key[0]!=peer}
        return await self.request('disconnect',peer_id=peer)

    async def connect(self,peer):return await self.request('connect',peer_id=peer)

    async def exchange(self,peer,frames,raw=None):
        result=await self.request('exchange',peer_id=peer,frames=frames,raw=None if raw is None else base64.b64encode(raw).decode())
        value=result['raw']
        result['raw']=None if value is None else base64.b64decode(value,validate=True)
        return result

    async def close(self):
        if self.closed:return
        self.closed=True
        if self.writer:
            self.writer.close()
            try:await self.writer.wait_closed()
            except ConnectionError:pass
        if self.reader_task:
            self.reader_task.cancel();await asyncio.gather(self.reader_task,return_exceptions=True)
        for task in self.tasks:task.cancel()
        if self.tasks:await asyncio.gather(*self.tasks,return_exceptions=True)
        if hasattr(self,'server'):
            self.server.close();await self.server.wait_closed()
        if self.process:
            try:await asyncio.wait_for(self.process.wait(),3)
            except asyncio.TimeoutError:
                self.process.terminate()
                try:await asyncio.wait_for(self.process.wait(),3)
                except asyncio.TimeoutError:self.process.kill();await self.process.wait()
        if hasattr(self,'directory'):self.directory.cleanup()


class SyncTransportService:
    """Trusted application-host binding; no LAN administration endpoint."""
    def __init__(self,host,sidecar,exchange):
        self.host,self.sidecar,self.exchange=host,sidecar,exchange

    @classmethod
    async def start(cls,runtime,*,executable,budget_bytes,grants=(),secret=None,synthetic_only=False,limits=None,settings_inventory=None,installed_sha256=None,ipc_parent=None):
        from .sync_transport import TransportHost
        from .sync_exchange import Exchange
        host=TransportHost(runtime,budget_bytes=budget_bytes,synthetic_only=synthetic_only,limits=limits,settings_inventory=settings_inventory)
        host.set_grants(grants)
        sidecar=Sidecar(executable,host,installed_sha256=installed_sha256,ipc_parent=ipc_parent)
        try:
            credentials=runtime.materials.conversations.credentials
            await sidecar.start(secret=local_identity_secret(credentials) if secret is None else secret)
            exchange=Exchange(host,sidecar);exchange.start()
            return cls(host,sidecar,exchange)
        except BaseException:
            await sidecar.close();raise

    def status(self):return self.host.status()
    def wake(self):self.exchange.wake()

    async def set_grants(self,grants):
        # Reuse actual current pairing authority; no peer-supplied request can
        # add a grant or alter a workspace/owner binding.
        grants=tuple(grants)
        # Withdraw host authority before waiting for any running exchange.
        self.host.set_grants(grants)
        await self.exchange.close()
        await self.sidecar.request('peers',peers=[g.transport() for g in grants])
        from .sync_exchange import Exchange
        self.exchange=Exchange(self.host,self.sidecar);self.exchange.start()

    async def close(self):
        await self.exchange.close();await self.sidecar.close()
