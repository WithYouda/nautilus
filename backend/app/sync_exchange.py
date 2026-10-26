"""Incremental pull sessions, resumable blobs, durable acknowledgments and wakeups."""
from __future__ import annotations

import asyncio
import hashlib
import random
from .sync_canonical import encode,parse
from .sync_storage import SyncStorageError
from .sync_receive import exact,descriptor,position
from .sync_transport import frame,fail,frame_size
from .content_resources import ensure_capacity


def intervals(entry,phase):
    high=entry['durable_received' if phase=='received' else 'applied']
    return ([(1,high)] if high else [])+[(r['first'],r['last']) for r in entry[phase+'_ranges']]


def subtract(wanted,known):
    result=[]
    for first,last in wanted:
        cursor=first
        for left,right in known:
            if right<cursor:continue
            if left>last:break
            if left>cursor:result.append((cursor,min(last,left-1)))
            cursor=max(cursor,right+1)
            if cursor>last:break
        if cursor<=last:result.append((cursor,last))
    return result


class Exchange:
    def __init__(self,host,transport):
        self.host=host;self.transport=transport;self.runtime=host.runtime
        self.blob_locks={};self.peer_locks={};self.events={};self.runners={}
        self.stopped=False;self.loop=None;self.generation={};self.after_chunk=lambda *args:None
        self.metrics=dict(changes=0,blob_bytes=0,chunks=0,groups_applied=0)

    async def _rpc(self,peer,connection,value,*,allow_new=False):
        result=await self.transport.exchange(peer,[value])
        if result['connection_id']!=connection and not allow_new:fail('connection_changed')
        for response in result['frames']:
            if response.get('type')=='error':
                code=response.get('data',{}).get('code','remote_error')
                if type(code) is not str or not code.replace('_','').isalnum():code='remote_error'
                raise SyncStorageError(code)
            if frame_size(response)>self.host.limits['frame_bytes']+4:fail('frame_limit')
        return result

    async def handshake(self,peer):
        info=await self.transport.connect(peer);connection=info['connection_id']
        if (peer,connection) not in self.host.sessions:
            result=await self._rpc(peer,connection,self.host.hello(peer),allow_new=True)
            connection=result['connection_id']
            if len(result['frames'])!=1 or result['frames'][0]['type']!='hello' or result['raw'] is not None:fail('hello_response')
            self.host.accept_hello(peer,connection,result['frames'][0]['data'])
        await self._purges(peer,connection)
        return connection

    async def _purges(self,peer,connection):
        from .sync_purge_control import page,merge_page
        ledger=self.host.purges.ledger
        def response(result,kind):
            if len(result['frames'])!=1 or result['frames'][0]['type']!=kind or result['raw'] is not None:
                fail('purge_response')
            return result['frames'][0]['data']
        # Receipt creation and newly discovered holders may require a second
        # pass. Continuous changes yield to the normal reconnect/backoff loop.
        for _ in range(4):
            local=ledger.digest()
            value=response(await self._rpc(peer,connection,frame('purge_inventory',dict(state_digest=local))),'purge_inventory')
            exact(value,'state_digest')
            if value['state_digest']==local:
                self.host.session(peer,connection,content=False).phase='content'
                self.host._clean()
                return
            self.host.session(peer,connection,content=False).phase='purges'
            try:
                after=None
                while True:
                    remote=response(await self._rpc(peer,connection,frame('want_purge_state',dict(after=after))),'purge_state')
                    merge_page(ledger,remote,self.host.purges.accept)
                    after=remote['next_page']
                    if after is None:break
                after=None
                while True:
                    outgoing=page(ledger,after,max_bytes=self.host.limits['frame_bytes'])
                    response(await self._rpc(peer,connection,frame('purge_state',outgoing)),'purge_inventory')
                    after=outgoing['next_page']
                    if after is None:break
            except SyncStorageError as error:
                if str(error)!='sync_purge_control_stale_page':raise
        fail('purge_state_changed')

    async def _remote_frontier(self,peer,connection):
        after=None;entries=[];seen=set()
        while True:
            result=await self._rpc(peer,connection,frame('frontier',dict(entries=[],next_page=after)))
            if len(result['frames'])!=1 or result['frames'][0]['type']!='frontier' or result['raw'] is not None:fail('frontier_response')
            value=result['frames'][0]['data'];exact(value,'entries next_page')
            self.host.validate_frontier(value['entries']);entries.extend(value['entries'])
            if len(encode(entries))>self.host.limits['window_bytes']:fail('frontier_budget')
            after=value['next_page']
            if after is None:break
            if type(after) is not str or after in seen:fail('page')
            seen.add(after)
        self.host.validate_frontier(entries)
        return entries

    def _known_group(self,group):
        return any(store.db.fetchone("SELECT 1 FROM sync_group WHERE group_id=? AND state='published'",(group,)) for store in self.runtime.stores.values())

    async def _manifest(self,peer,connection,group):
        with self.runtime.access():
            if self._known_group(group):return None
            row=self.host.db.fetchone('SELECT manifest_cipher FROM sync_receive_group WHERE group_id=?',(group,))
            if row:return parse(self.host.cipher.open(row[0]))
        result=await self._rpc(peer,connection,frame('want_group',dict(group_id=group)))
        if len(result['frames'])!=1 or result['raw'] is not None:fail('manifest_response')
        value=result['frames'][0]
        if value['type']=='group_manifest':manifest=value['data']
        elif value['type']=='group_manifest_blob':
            data=value['data'];exact(data,'group_id payload');descriptor(data['payload'])
            if data['group_id']!=group or data['payload']['codec']!='json':fail('manifest_response')
            with self.runtime.access(),self.runtime.internal(),self.host.db.transaction(immediate=True) as c:
                old=c.execute('SELECT peer_id,payload_json FROM sync_transport_manifest WHERE group_id=?',(group,)).fetchone()
                if old and (old[0]!=peer or parse(old[1].encode())!=data['payload']):fail('manifest_collision')
                c.execute('INSERT OR IGNORE INTO sync_transport_manifest VALUES (?,?,?)',(group,peer,encode(data['payload']).decode()))
            raw=await self._blob(peer,connection,group,data['payload'],manifest=True)
            manifest=parse(raw)
            with self.runtime.access(),self.runtime.internal(),self.host.db.transaction(immediate=True) as c:
                c.execute('DELETE FROM sync_transport_manifest WHERE group_id=?',(group,))
        else:fail('manifest_response')
        if manifest['group_id']!=group:fail('manifest_response')
        self.host.stage_space(len(encode(manifest)))
        with self.runtime.access():
            self.host._clean()
            self.host.receiver.receive_manifest(peer,manifest,max_bytes=max(self.host.limits['frame_bytes'],len(encode(manifest))))
        return manifest

    async def _accept_changes(self,peer,connection,changes):
        if type(changes) is not list or not 1<=len(changes)<=self.host.limits['batch_changes']:fail('batch_limit')
        for change in changes:
            group=change['group_id'];manifest=await self._manifest(peer,connection,group)
            if manifest is None:
                # Do not feed our own forwarded stream back into the source
                # allocator. Verify exact immutable position/digest instead.
                from .sync_storage import _hash
                with self.runtime.access():
                    store=self.runtime.stores[change['partition']]
                    found=store.db.fetchone('SELECT change_digest FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?',(change['actor_id'],change['partition'],change['seq']))
                    if found is None or found[0]!=_hash(b'nautilus/change/3\0',change):fail('known_group_collision')
                continue
            with self.runtime.access():
                exists=self.runtime.stores[change['partition']].db.fetchone('SELECT 1 FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',(change['actor_id'],change['partition'],change['seq']))
            if not exists:self.host.stage_space(len(encode(change)))
            with self.runtime.access():
                self.host._clean();self.host.receiver.receive_change(peer,change)
            self.metrics['changes']+=1
            self.host.session(peer,connection).groups.add(group)

    async def _range(self,peer,connection,stream,first,last):
        cursor=first
        while cursor<=last:
            result=await self._rpc(peer,connection,frame('want_range',dict(stream=stream,ranges=[dict(first=cursor,last=last)])))
            if len(result['frames'])!=1 or result['raw'] is not None:fail('range_response')
            if result['frames'][0]['type']=='redacted_range':
                value=result['frames'][0]['data'];exact(value,'entries')
                if type(value['entries']) is not list or not 1<=len(value['entries'])<=self.host.limits['batch_changes']:fail('batch_limit')
                for proof in value['entries']:
                    actor,part,seq=position(proof['position'])
                    if actor!=stream['actor_id'] or part!=stream['partition'] or seq!=cursor or seq>last:fail('range_response')
                    manifest=await self._manifest(peer,connection,proof['group_id'])
                    if manifest is not None:
                        self.host.receiver.receive_redaction(peer,proof)
                    else:
                        with self.runtime.access():
                            old=self.runtime.stores[part].db.fetchone('SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',(actor,part,seq))
                            if old is None:fail('known_group_collision')
                            changed=parse(old[0].encode())!=proof
                        if changed:
                            self.host.receiver.receive_redaction(peer,proof)
                        if proof.get('replacement'):
                            # The durable proof can survive a disconnected
                            # download. An unchanged proof still needs its new
                            # body until the verified archive has been installed.
                            try:self.host.receiver._archived_safe(proof)
                            except SyncStorageError as error:
                                if str(error) not in {'sync_receive_history_replacement_required','sync_receive_incomplete_payloads'}:raise
                                await self._blob(peer,connection,proof['group_id'],proof['replacement']['revision']['payload'])
                    cursor+=1
                continue
            if result['frames'][0]['type']!='change_batch':fail('range_response')
            data=result['frames'][0]['data'];exact(data,'batch_id part last changes')
            if data['part']!=0 or data['last'] is not True:fail('batch_part')
            changes=data['changes']
            expected=cursor
            for change in changes:
                if change['actor_id']!=stream['actor_id'] or change['partition']!=stream['partition'] or change['seq']!=expected or change['seq']>last:fail('range_response')
                expected+=1
            if expected==cursor:fail('range_unavailable')
            await self._accept_changes(peer,connection,changes);cursor=expected

    async def _complete_members(self,peer,connection,manifest):
        if manifest['group_id'] not in self.host.session(peer,connection).groups:
            actor,partition,seq=position(manifest['members'][0]['position'])
            await self._range(peer,connection,dict(actor_id=actor,partition=partition),seq,seq)
        for member in manifest['members']:
            actor,partition,seq=position(member['position'])
            with self.runtime.access():
                store=self.runtime.stores[partition]
                known=store.db.fetchone('SELECT 1 FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',(actor,partition,seq)) or store.db.fetchone('SELECT 1 FROM sync_journal WHERE actor_id=? AND partition=? AND seq=?',(actor,partition,seq))
                proof=store.db.fetchone('SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',(actor,partition,seq))
                if proof:
                    value=parse(proof[0].encode())
                    if value['object']['kind'] in {'learning_stream','learning_evidence_stream'} and not value.get('replacement'):known=None
            if not known:await self._range(peer,connection,dict(actor_id=actor,partition=partition),seq,seq)

    async def _blob(self,peer,connection,group,payload,*,manifest=False):
        # Hash-only wire requests are scoped by the session's manifest grants.
        # Serialize the same hash across groups so one verified ack cannot
        # retire another concurrent transfer's source cache.
        async with self.blob_locks.setdefault((peer,payload['sha256']),asyncio.Lock()):
            return await self._blob_locked(peer,connection,group,payload,manifest=manifest)

    async def _blob_locked(self,peer,connection,group,payload,*,manifest=False):
        sha=payload['sha256']
        if not manifest:
            with self.runtime.access():
                if self.host.db.fetchone('SELECT 1 FROM sync_receive_blob WHERE group_id=? AND sha256=?',(group,sha)):return None
        self.host.stage_space(payload['byte_length'])
        after=None;info=None;hashes=[]
        while True:
            request=dict(sha256=sha)
            if after is not None:request['after_index']=after
            result=await self._rpc(peer,connection,frame('want_blob_manifest',request))
            if len(result['frames'])!=1 or result['raw'] is not None:fail('blob_manifest_response')
            message=result['frames'][0]
            if message['type']=='blob_manifest':
                if after is not None:fail('manifest_page')
                info=message['data'];break
            if message['type']!='blob_manifest_page':fail('blob_manifest_response')
            page=message['data'];exact(page,'sha256 byte_length chunk_bytes first_index chunk_hashes next_index')
            if page['first_index']!=len(hashes) or not page['chunk_hashes']:fail('manifest_page')
            header={key:page[key] for key in ('sha256','byte_length','chunk_bytes')}
            if info is not None and info!=header:fail('manifest_page')
            info=header;hashes.extend(page['chunk_hashes'])
            if len(hashes)*64>self.host.limits['window_bytes']:fail('manifest_budget')
            after=page['next_index']
            if after is None:
                info={**info,'chunk_hashes':hashes};break
            if after!=len(hashes):fail('manifest_page')
        if info['sha256']!=sha or info['byte_length']!=payload['byte_length'] or info['chunk_bytes']>self.host.session(peer,connection).limits['chunk_bytes']:fail('blob_manifest_response')
        self.host._cache_mark(group,sha);self.host.blobs.register(peer,group,payload,info)
        for gap in self.host.blobs.missing(peer,group,sha):
            for index in range(gap['first_index'],gap['last_index']+1):
                self.host.session(peer,connection)
                result=await self._rpc(peer,connection,frame('want_blob',dict(sha256=sha,missing_chunks=[dict(first_index=index,last_index=index)])))
                expected=frame('blob_chunk',dict(sha256=sha,index=index,byte_length=min(info['chunk_bytes'],info['byte_length']-index*info['chunk_bytes']),chunk_sha256=info['chunk_hashes'][index]))
                if result['frames']!=[expected] or result['raw'] is None:fail('chunk_response')
                await asyncio.to_thread(self.host.blobs.put,peer,group,sha,index,result['raw'])
                self.metrics['chunks']+=1;self.metrics['blob_bytes']+=len(result['raw'])
                self.after_chunk(group,sha,index)
        if not await asyncio.to_thread(self.host.blobs.verify,peer,group,sha):fail('blob_integrity')
        ensure_capacity(payload['byte_length'])
        raw=b''.join(self.host.blobs.iter_bytes(peer,group,sha))
        if not manifest:
            self.host.stage_space(len(raw))
            with self.runtime.access():
                self.host._clean();self.host.receiver.receive_blob(peer,group,sha,raw)
        self.host._discard(peer,group,sha)
        await self._rpc(peer,connection,frame('blob_verified',dict(sha256=sha)))
        return raw if manifest else None

    def _pending(self,peer):
        with self.runtime.access():
            return [(r['group_id'],parse(self.host.cipher.open(r['manifest_cipher']))) for r in self.host.db.fetchall("SELECT group_id,manifest_cipher FROM sync_receive_group WHERE peer_id=? AND state='staged' ORDER BY group_id",(peer,))]

    async def _download_group(self,peer,connection,group,manifest):
        with self.runtime.access():
            if self._known_group(group):return
        await self._complete_members(peer,connection,manifest)
        from .sync_receive import adapter
        needed={}
        for member in manifest['members']:
            actor,part,seq=position(member['position'])
            with self.runtime.access():
                if self._known_group(group):return
                store=self.runtime.stores[part]
                redacted=store.db.fetchone('SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',(actor,part,seq))
                if redacted:
                    proof=parse(redacted[0].encode())
                    if proof.get('replacement'):
                        revision=proof['replacement']['revision']
                    else:
                        if proof['object']['kind'] in {'learning_stream','learning_evidence_stream'}:fail('history_replacement_required')
                        continue
                else:
                    row=store.db.fetchone('SELECT change_cipher FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',(actor,part,seq))
                    if row is None:fail('incomplete_members')
                    revision=parse(store.cipher.open(row[0]))['revision']
            # The original manifest remains immutable after a purge. Only
            # surviving members can authorize fetching its body descriptors.
            await self._blob(peer,connection,group,revision['payload'])
            with self.runtime.access():
                if self._known_group(group):return
                body=parse(self.host.receiver._blob(group,revision['payload']['sha256']))
                if redacted:
                    from .sync_history_store import validate
                    validate(self.runtime,proof,body)
                else:
                    adapter(revision['kind']).validate_payload(revision,body)
                    for p in adapter(revision['kind']).required_blobs(revision,body):needed[p['sha256']]=p
        for payload in sorted(needed.values(),key=lambda p:(p['byte_length'],p['sha256'])):
            with self.runtime.access():
                if self._known_group(group):return
            await self._blob(peer,connection,group,payload)
        self._apply_ready(peer)

    def _apply_ready(self,peer):
        """A completed small dependency must not wait for an unrelated blob."""
        while True:
            advanced=False
            for group,manifest in self._pending(peer):
                with self.runtime.access():
                    disposed=any(self.runtime.stores[m['position']['stream']['partition']].db.fetchone(
                        'SELECT 1 FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',position(m['position'])) for m in manifest['members'])
                    if not disposed and any(not self.host.db.fetchone('SELECT 1 FROM sync_receive_blob WHERE group_id=? AND sha256=?',(group,p['sha256'])) for p in manifest['required_payloads']):continue
                    if any(not self.runtime.stores[m['position']['stream']['partition']].db.fetchone('SELECT 1 FROM sync_inbox WHERE actor_id=? AND partition=? AND seq=?',position(m['position'])) for m in manifest['members']):continue
                try:
                    with self.runtime.access():
                        self.host._clean();self.host.receiver.apply(group)
                except SyncStorageError as error:
                    if str(error) not in {'sync_receive_dependency_missing','sync_receive_history_dependency_missing','sync_receive_learning_reference_incomplete',
                                          'sync_purge_continuation_parent_unavailable',
                                          'sync_clock_active_period_conflict',
                                          'sync_receive_incomplete_payloads','sync_receive_incomplete_members',
                                          'sync_receive_history_replacement_required'}:raise
                else:advanced=True;self.metrics['groups_applied']+=1
            if not advanced:return

    async def sync(self,peer):
        lock=self.peer_locks.setdefault(peer,asyncio.Lock())
        async with lock:
            try:
                connection=await self.handshake(peer)
                remote=await self._remote_frontier(peer,connection)
                local=self.host.frontier(limit=100000)['entries']
                known={(e['stream']['actor_id'],e['stream']['partition']):e for e in local}
                for entry in remote:
                    stream=entry['stream'];existing=known.get((stream['actor_id'],stream['partition']))
                    for first,last in subtract(intervals(entry,'applied'),intervals(existing,'received') if existing else []):
                        await self._range(peer,connection,stream,first,last)
                pending=sorted(self._pending(peer),key=lambda item:sum(p['byte_length'] for p in item[1]['required_payloads']))
                # A small independent group can finish while the other worker
                # is downloading an earlier, large group in the same stream.
                queue=asyncio.Queue()
                for item in pending:queue.put_nowait(item)
                async def worker():
                    while not queue.empty():
                        try:group,manifest=queue.get_nowait()
                        except asyncio.QueueEmpty:return
                        await self._download_group(peer,connection,group,manifest)
                workers=[asyncio.create_task(worker()) for _ in range(self.host.session(peer,connection).limits['attachment_streams'])]
                try:await asyncio.gather(*workers)
                finally:
                    for task in workers:
                        if not task.done():task.cancel()
                    await asyncio.gather(*workers,return_exceptions=True)
                # Dependencies can span groups/partitions. Retry projections only;
                # all bytes already durable and no service commands are called.
                self._apply_ready(peer)
                if self._pending(peer):fail('dependencies_pending')
                ack=self.host.frontier(limit=100000)['entries']
                # Bound each ack frame independently; the peer records only
                # durable applied values, never socket-send success.
                page=[]
                for entry in ack:
                    candidate=frame('applied_ack',dict(entries=page+[entry]))
                    if frame_size(candidate)>self.host.session(peer,connection).limits['frame_bytes']+4:
                        await self._rpc(peer,connection,frame('applied_ack',dict(entries=page)));page=[]
                    page.append(entry)
                if page:await self._rpc(peer,connection,frame('applied_ack',dict(entries=page)))
                self.host.errors.pop(peer,None)
                return dict(self.metrics)
            except BaseException as error:
                if not isinstance(error,asyncio.CancelledError):self.host.errors[peer]='sync_paused'
                try:await self.transport.disconnect(peer)
                except Exception:pass
                raise

    async def announce(self,peer):
        connection=await self.handshake(peer)
        await self._rpc(peer,connection,frame('changed',dict(streams=[])))

    def wake(self,peer=None):
        if self.loop is None or self.stopped:return
        def signal():
            for key,event in self.events.items():
                if peer is None or key==peer:event.set()
        self.loop.call_soon_threadsafe(signal)

    def start(self):
        self.loop=asyncio.get_running_loop();self.host.changed=self.wake
        self.runtime.commit_listeners.append(self.wake)
        for peer in self.host.grants:
            self.events[peer]=asyncio.Event();self.events[peer].set()
            self.runners[peer]=asyncio.create_task(self._run(peer))

    async def _run(self,peer):
        event=self.events[peer];backoff=1
        while not self.stopped and peer in self.host.grants:
            await event.wait();event.clear()
            # Fixed first wake deadline merges bursts without extending beyond
            # the requested 100ms/500ms envelope under continuous commits.
            await asyncio.sleep(.1)
            try:
                generation=self.host.generation()
                if self.generation.get(peer)!=generation:
                    await self.announce(peer)
                await self.sync(peer)
                self.generation[peer]=generation;backoff=1
            except asyncio.CancelledError:raise
            except Exception:
                event.clear()
                try:await asyncio.wait_for(event.wait(),random.uniform(backoff*.8,backoff*1.2))
                except asyncio.TimeoutError:pass
                backoff=min(backoff*2,30);event.set()

    async def close(self):
        self.stopped=True;self.host.changed=None
        if self.wake in self.runtime.commit_listeners:self.runtime.commit_listeners.remove(self.wake)
        for task in self.runners.values():task.cancel()
        if self.runners:await asyncio.gather(*self.runners.values(),return_exceptions=True)
