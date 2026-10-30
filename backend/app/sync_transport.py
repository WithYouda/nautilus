"""Host authority and bounded metadata/blob exchanges over the Rust sidecar.

Only this process touches business storage. A connection and a durable receipt
are never treated as an applied acknowledgment. Complete admission requires
the actual host schema/settings inventory; synthetic hosts opt in explicitly.
"""
from __future__ import annotations

import hashlib
import threading
import shutil
from dataclasses import dataclass,field

from .sync_canonical import encode,parse,MAX_SAFE_INTEGER
from .sync_storage import SyncStorageError
from .sync_registry import load_registry
from .sync_receive import exact,identifier,descriptor,digest,position
from .sync_blobs import BlobStore
from .purge_storage import directory
from .content_resources import ensure_capacity

LIMITS=dict(frame_bytes=256*1024,batch_changes=128,batch_bytes=2*1024*1024,
            chunk_bytes=256*1024,attachment_streams=2,window_bytes=8*1024*1024)
PARTIAL_CAP='nautilus.synthetic.s4'


def fail(code):raise SyncStorageError('sync_transport_'+code)


def frame(kind,data=None):
    return {'type':kind} if data is None else {'type':kind,'data':data}


def frame_size(value):return len(encode(dict(major=3,minor=0,frame=value)))+4


def integer(value,low=0):
    if type(value) is not int or not low<=value<=MAX_SAFE_INTEGER:fail('integer')
    return value


@dataclass(frozen=True)
class Grant:
    id:str
    address:dict
    pairing_id:str
    workspace_id:str
    owners:frozenset[str]
    local_confirmed:bool
    remote_confirmed:bool

    def transport(self):
        return {key:getattr(self,key) for key in ('id','address','pairing_id','workspace_id','local_confirmed','remote_confirmed')}


@dataclass
class Session:
    peer:str
    pairing:str
    phase:str='purges'
    limits:dict=field(default_factory=lambda:dict(LIMITS))
    groups:set=field(default_factory=set)
    blobs:dict=field(default_factory=dict)
    manifests:dict=field(default_factory=dict)


class TransportHost:
    def __init__(self,runtime,*,budget_bytes,synthetic_only=False,limits=None,settings_inventory=None):
        registry=load_registry()
        if not registry['complete_sync_supported'] and not synthetic_only:fail('complete_capability_unavailable')
        if not synthetic_only:
            if settings_inventory is None:fail('complete_inventory_required')
            from .sync_registry import require_complete_support
            with runtime.access():
                require_complete_support(runtime.databases['main'].connection,runtime.databases['learning'].connection,
                    settings_inventory,registry)
        self.runtime=runtime;self.receiver=runtime.receiver;self.db=runtime.databases['main']
        self.cipher=runtime.stores['main'].cipher
        self.registry_digest=hashlib.sha256(encode(registry)).hexdigest()
        self.complete_sync_supported=not synthetic_only
        self.capabilities={PARTIAL_CAP} if synthetic_only else {value['required'] for value in registry['capabilities'].values()}
        self.limits=dict(LIMITS if limits is None else limits)
        exact(self.limits,' '.join(LIMITS))
        for key,value in self.limits.items():
            integer(value,1)
            if value>LIMITS[key]:fail('limits')
        self.grants={};self.retiring_grants={};self.sessions={};self.device_id=None;self.errors={};self.changed=None
        if not callable(budget_bytes):integer(budget_bytes,1)
        self._stage_budget=(lambda:integer(budget_bytes())//2) if callable(budget_bytes) else budget_bytes//2
        self.lock=threading.RLock();self.outbound={}
        self.blobs=BlobStore(directory(self.db.database_path)/'sync-v3-transfer',self.cipher,
            budget_bytes=self._stage_budget,chunk_bytes=LIMITS['chunk_bytes'],authorize=self._authorize_blob)
        self.receiver.authorize=self.authorized_owners
        self.purges=runtime.purges
        self.purges.transport=self
        self.prune_copies()

    @property
    def stage_budget(self):
        return self._stage_budget() if callable(self._stage_budget) else self._stage_budget

    @stage_budget.setter
    def stage_budget(self,value):
        self._stage_budget=value

    def set_grants(self,grants):
        with self.lock,self.runtime.gate.lock:
            result={}
            for grant in grants:
                if not isinstance(grant,Grant) or grant.id in result:fail('grant')
                if (not grant.local_confirmed or not grant.remote_confirmed or grant.workspace_id!=self.runtime.workspace
                    or not grant.owners or grant.owners!=set(self.runtime.owner_mapping.values())):fail('grant')
                identifier(grant.id);identifier(grant.pairing_id)
                result[grant.id]=grant
            unchanged={peer for peer,grant in result.items() if self.grants.get(peer)==grant}
            previous=self.grants
            # Retire changed authority before durable bookkeeping. A write
            # failure must not leave the revoked peer authorized; additions
            # become visible only once membership persistence succeeds.
            self.grants={peer:grant for peer,grant in previous.items() if peer in unchanged}
            self.sessions={key:s for key,s in self.sessions.items() if s.peer in unchanged}
            self.outbound={key:value for key,value in self.outbound.items() if key[0] in unchanged}
            for peer,old in previous.items():
                if peer not in result or result[peer].pairing_id!=old.pairing_id:
                    self.retiring_grants[(peer,old.pairing_id)]=old
            for peer,pairing in list(self.retiring_grants):
                self.purges.ledger.record_pair(peer,pairing,active=False)
                self.retiring_grants.pop((peer,pairing))
            for grant in result.values():
                self.purges.ledger.record_pair(grant.id,grant.pairing_id)
            self.grants=result

    def authorized_owners(self,workspace,peer):
        grant=self.grants.get(peer)
        return set(grant.owners) if grant and workspace==grant.workspace_id and grant.local_confirmed and grant.remote_confirmed else set()

    def _grant(self,peer):
        if not self.authorized_owners(self.runtime.workspace,peer):fail('unauthorized_peer')
        return self.grants[peer]

    def _clean(self):
        self.runtime.require_ready()

    def hello(self,peer):
        grant=self._grant(peer)
        if not self.device_id:fail('identity_required')
        return frame('hello',dict(workspace_id=self.runtime.workspace,device_id=self.device_id,
            pairing_id=grant.pairing_id,min_major=3,max_major=3,minor=0,registry_version=1,
            registry_digest=self.registry_digest,capabilities=sorted(self.capabilities),limits=self.limits))

    def accept_hello(self,peer,connection,data):
        grant=self._grant(peer)
        exact(data,'workspace_id device_id pairing_id min_major max_major minor registry_version registry_digest capabilities limits')
        if (data['workspace_id']!=self.runtime.workspace or data['device_id']!=peer or data['pairing_id']!=grant.pairing_id):fail('hello_identity')
        if (type(data['min_major']) is not int or type(data['max_major']) is not int or not data['min_major']<=3<=data['max_major']
            or data['minor']!=0 or data['registry_version']!=1 or data['registry_digest']!=self.registry_digest
            or type(data['capabilities']) is not list or set(data['capabilities'])!=self.capabilities):fail('capability')
        exact(data['limits'],' '.join(LIMITS))
        for key,value in data['limits'].items():
            if type(value) is not int or not 1<=value<=LIMITS[key]:fail('limits')
        limits={key:min(value,data['limits'][key]) for key,value in self.limits.items()}
        key=(peer,connection)
        if key in self.sessions:fail('duplicate_hello')
        self.sessions[key]=Session(peer,grant.pairing_id,limits=limits)
        return self.hello(peer)

    def session(self,peer,connection,*,content=True):
        grant=self._grant(peer);session=self.sessions.get((peer,connection))
        if session is None or session.pairing!=grant.pairing_id or content and session.phase!='content':fail('session_phase')
        if content:self._clean()
        return session

    def closed(self,peer,connection):
        existed=self.sessions.pop((peer,connection),None)
        if not self.sessions:
            try:self.prune_copies()
            except (SyncStorageError,OSError):self.errors[peer]='staging_cleanup_pending'
        if existed is not None and self.changed and peer in self.grants:self.changed(peer)

    def frontier(self,*,after=None,limit=64):
        """Journal/cursor metadata only. Never scans business tables or blobs."""
        with self.runtime.access():
            entries=[]
            for partition,store in self.runtime.stores.items():
                published={row[0]:row[1] for row in store.db.fetchall('SELECT actor_id,max(seq) FROM sync_journal WHERE partition=? AND published=1 GROUP BY actor_id',(partition,))}
                cursors={row['actor_id']:row for row in store.db.fetchall('SELECT * FROM sync_cursor WHERE partition=?',(partition,))}
                for actor in published.keys()|cursors.keys():
                    row=cursors.get(actor)
                    if row and row['quarantined']:fail('stream_quarantined')
                    ranges=store.db.fetchall('SELECT phase,first_seq,last_seq FROM sync_sparse_range WHERE actor_id=? AND partition=? ORDER BY first_seq',(actor,partition))
                    entries.append(dict(stream=dict(actor_id=actor,partition=partition),durable_received=row['received'] if row else published[actor],applied=row['applied'] if row else published[actor],
                        received_ranges=[dict(first=r[1],last=r[2]) for r in ranges if r[0]=='received'],
                        applied_ranges=[dict(first=r[1],last=r[2]) for r in ranges if r[0]=='applied']))
            entries.sort(key=lambda item:(item['stream']['actor_id'],item['stream']['partition']))
            if after is not None:
                key=parse(after.encode())
                if type(key) is not list or len(key)!=2 or any(type(v) is not str for v in key):fail('page')
                entries=[item for item in entries if (item['stream']['actor_id'],item['stream']['partition'])>tuple(key)]
            page=entries[:limit]
            next_page=encode([page[-1]['stream']['actor_id'],page[-1]['stream']['partition']]).decode() if len(entries)>len(page) else None
            return dict(entries=page,next_page=next_page)

    def generation(self):
        with self.runtime.access():
            return tuple(s.db.fetchone('SELECT generation FROM sync_transport_notify WHERE singleton=1')[0] for s in self.runtime.stores.values())

    def _manifest(self,peer,group):return self.receiver.export_manifest(peer,group)

    def _bind(self,session,group,manifest):
        session.groups.add(group)
        for p in self.receiver.export_payloads(session.peer,group):session.blobs.setdefault(p['sha256'],(group,p,False))

    def _authorize_blob(self,peer,group,payload):
        with self.runtime.access():
            self._grant(peer);self._clean()
            cached=self.outbound.get((peer,group,payload['sha256']))
            if cached==payload:
                if payload in self.receiver.export_payloads(peer,group):return
                raw=encode(self._manifest(peer,group)[0])
                if payload==dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'):return
                fail('blob_unavailable')
            row=self.db.fetchone('SELECT peer_id,payload_json FROM sync_transport_manifest WHERE group_id=?',(group,))
            if row and row['peer_id']==peer and parse(row['payload_json'].encode())==payload:return
            row=self.db.fetchone('SELECT manifest_cipher,peer_id,state FROM sync_receive_group WHERE group_id=?',(group,))
            if row and row['peer_id']==peer and row['state']!='applied':
                manifest=parse(self.cipher.open(row['manifest_cipher']))
                safe=self.receiver._safe_payloads(manifest,self.receiver._owners(peer))
                if self.purges.all_fences() or self.receiver._proofs(manifest,self.receiver._owners(peer)):
                    if self.receiver.pending_payloads(peer,group).get(payload['sha256'])==payload:return
                elif payload in manifest['required_payloads']:return
            if row and row['peer_id']==peer and row['state']=='applied':
                manifest=parse(self.cipher.open(row['manifest_cipher']))
                safe=self.receiver._safe_payloads(manifest,self.receiver._owners(peer))
                if safe.get(payload['sha256'])==payload:return
            fail('blob_unavailable')

    def stage_space(self,byte_count):
        """Separate bounded SQL and encrypted-file staging pools, no eviction."""
        with self.runtime.access():
            self._clean()
            used=self.db.fetchone("SELECT coalesce(sum(length(manifest_cipher)+length(plan_cipher)),0) FROM sync_receive_group WHERE state!='applied'")[0]
            used+=self.db.fetchone('SELECT coalesce(sum(length(content_cipher)),0) FROM sync_receive_blob')[0]
            used+=sum(store.db.fetchone('SELECT coalesce(sum(length(change_cipher)),0) FROM sync_inbox WHERE applied=0')[0] for store in self.runtime.stores.values())
            needed=byte_count*2+4096
            if used+needed>self.stage_budget:fail('staging_budget')
            if shutil.disk_usage(self.db.database_path.parent).free<needed:fail('staging_space')

    def prune_copies(self):
        """Recover cache retirement; never discard the only received chunks."""
        for group,sha in self.db.fetchall('SELECT group_id,sha256 FROM sync_transport_cache'):
            published=any(s.db.fetchone("SELECT 1 FROM sync_group WHERE group_id=? AND state='published'",(group,)) for s in self.runtime.stores.values())
            received=self.db.fetchone('SELECT 1 FROM sync_receive_blob WHERE group_id=? AND sha256=?',(group,sha))
            if published or received:
                self.blobs.discard_local_copy(group,sha)
            if not self.blobs.local_files(group,sha):
                with self.runtime.internal(),self.db.transaction(immediate=True) as c:
                    c.execute('DELETE FROM sync_transport_cache WHERE group_id=? AND sha256=?',(group,sha))

    def _cache_mark(self,group,sha):
        with self.runtime.access(),self.runtime.internal(),self.db.transaction(immediate=True) as c:
            self._clean()
            c.execute('INSERT OR IGNORE INTO sync_transport_cache VALUES (?,?)',(group,sha))

    def _discard(self,peer,group,sha):
        self.blobs.discard(peer,group,sha)
        with self.runtime.internal(),self.db.transaction(immediate=True) as c:
            c.execute('DELETE FROM sync_transport_cache WHERE group_id=? AND sha256=?',(group,sha))

    def _blob_manifest(self,peer,session,sha):
        context=session.blobs.get(sha)
        if context is None:fail('blob_unavailable')
        group,payload,is_manifest=context
        if sha in session.manifests:return session.manifests[sha]
        count=(payload['byte_length']+session.limits['chunk_bytes']-1)//session.limits['chunk_bytes']
        if count*64>session.limits['window_bytes']:fail('manifest_budget')
        if payload['byte_length']>self.blobs.budget_bytes:fail('staging_budget')
        self.outbound[peer,group,sha]=payload
        self._cache_mark(group,sha)
        raw=encode(self._manifest(peer,group)[0]) if is_manifest else self.receiver.export_blob(peer,group,sha)
        chunk=session.limits['chunk_bytes']
        manifest=dict(sha256=sha,byte_length=len(raw),chunk_bytes=chunk,chunk_hashes=[hashlib.sha256(raw[i:i+chunk]).hexdigest() for i in range(0,len(raw),chunk)])
        self._cache_mark(group,sha);self.blobs.register(peer,group,payload,manifest)
        for gap in self.blobs.missing(peer,group,sha):
            for i in range(gap['first_index'],gap['last_index']+1):self.blobs.put(peer,group,sha,i,raw[i*chunk:(i+1)*chunk])
        if not self.blobs.verify(peer,group,sha):fail('blob_integrity')
        session.manifests[sha]=manifest
        return manifest

    def handle(self,peer,connection,frames,raw=None):
        """One bounded host request. Called outside network IO by IPC dispatcher."""
        try:
            if type(frames) is not list or len(frames)!=1:fail('request_frames')
            value=frames[0]
            if type(value) is not dict or set(value)!={'type','data'}:fail('frame')
            kind,data=value['type'],value['data']
            with self.lock:
                if kind=='hello':return [self.accept_hello(peer,connection,data)],None
                control={'purge_inventory','want_purge_state','purge_state'}
                session=self.session(peer,connection,content=kind not in control)
                if raw is not None:fail('unexpected_bytes')
                if frame_size(value)>session.limits['frame_bytes']+4:fail('frame_limit')
                if kind=='purge_inventory':
                    exact(data,'state_digest');digest(data['state_digest'])
                    current=self.purges.ledger.digest()
                    session.phase='content' if data['state_digest']==current else 'purges'
                    if session.phase=='content':self._clean()
                    return [frame('purge_inventory',dict(state_digest=current))],None
                if kind=='want_purge_state':
                    from .sync_purge_control import page
                    exact(data,'after')
                    session.phase='purges'
                    return [frame('purge_state',page(self.purges.ledger,data['after'],max_bytes=session.limits['frame_bytes']))],None
                if kind=='purge_state':
                    from .sync_purge_control import merge_page
                    session.phase='purges'
                    result=merge_page(self.purges.ledger,data,self.purges.accept)
                    return [frame('purge_inventory',dict(state_digest=result))],None
                if kind=='frontier':
                    exact(data,'entries next_page')
                    if data['entries']!=[]:fail('frontier_request')
                    result=self.frontier(after=data['next_page'])
                    while frame_size(frame('frontier',result))>session.limits['frame_bytes']+4:
                        if len(result['entries'])<=1:fail('frontier_limit')
                        result=self.frontier(after=data['next_page'],limit=len(result['entries'])//2)
                    return [frame('frontier',result)],None
                if kind=='want_range':
                    exact(data,'stream ranges');exact(data['stream'],'actor_id partition')
                    stream=data['stream'];identifier(stream['actor_id'])
                    if stream['partition'] not in self.runtime.stores or type(data['ranges']) is not list or not data['ranges']:fail('range')
                    rows=[];budget=session.limits['batch_changes'];redacted=None
                    def response(values):
                        return frame('redacted_range',dict(entries=values)) if redacted else frame('change_batch',dict(batch_id='range',part=0,last=True,changes=values))
                    for bounds in data['ranges']:
                        exact(bounds,'first last');integer(bounds['first'],1);integer(bounds['last'],bounds['first'])
                        store=self.runtime.stores[stream['partition']]
                        with self.runtime.access():
                            candidates=store.db.fetchall('SELECT seq,group_id,change_cipher FROM sync_journal WHERE actor_id=? AND partition=? AND published=1 AND seq BETWEEN ? AND ? ORDER BY seq LIMIT ?',
                                (stream['actor_id'],stream['partition'],bounds['first'],bounds['last'],budget+1))
                        for seq,group,encrypted in candidates:
                            proof=store.db.fetchone('SELECT proof_json FROM sync_redaction WHERE actor_id=? AND partition=? AND seq=?',(stream['actor_id'],stream['partition'],seq))
                            is_redacted=proof is not None
                            if redacted is not None and is_redacted!=redacted:return [response(rows)],None
                            redacted=is_redacted
                            if proof is not None:
                                change=parse(proof[0].encode())
                            else:
                                values=self.runtime.export_range(stream['partition'],seq,seq,actor=stream['actor_id'])
                                if len(values)!=1:fail('range_unavailable')
                                change=values[0]
                            # Scope whole groups before revealing either changes
                            # or a capability to request their payload hashes.
                            manifest,_=self._manifest(peer,group)
                            self._bind(session,group,manifest)
                            proposed=response(rows+[change])
                            if len(rows)>=budget or frame_size(proposed)>session.limits['frame_bytes']+4:
                                if not rows:fail('change_limit')
                                return [response(rows)],None
                            rows.append(change)
                    if not rows:fail('range_unavailable')
                    return [response(rows)],None
                if kind=='want_group':
                    exact(data,'group_id');group=data['group_id']
                    if group not in session.groups:fail('group_unavailable')
                    manifest,_=self._manifest(peer,group);self._bind(session,group,manifest)
                    result=frame('group_manifest',manifest)
                    if frame_size(result)<=session.limits['frame_bytes']+4:return [result],None
                    content=encode(manifest);p=dict(sha256=hashlib.sha256(content).hexdigest(),byte_length=len(content),codec='json')
                    session.blobs[p['sha256']]=(group,p,True)
                    return [frame('group_manifest_blob',dict(group_id=group,payload=p))],None
                if kind=='want_blob_manifest':
                    if type(data) is not dict or set(data) not in ({'sha256'},{'sha256','after_index'}):fail('fields')
                    digest(data['sha256'])
                    manifest=self._blob_manifest(peer,session,data['sha256'])
                    result=frame('blob_manifest',manifest)
                    if 'after_index' not in data and frame_size(result)<=session.limits['frame_bytes']+4:return [result],None
                    first=integer(data.get('after_index',0));count=len(manifest['chunk_hashes'])
                    if first>=count:fail('manifest_page')
                    size=count-first
                    while True:
                        end=first+size
                        result=frame('blob_manifest_page',dict(sha256=manifest['sha256'],byte_length=manifest['byte_length'],chunk_bytes=manifest['chunk_bytes'],first_index=first,chunk_hashes=manifest['chunk_hashes'][first:end],next_index=end if end<count else None))
                        if frame_size(result)<=session.limits['frame_bytes']+4:return [result],None
                        if size<=1:fail('blob_manifest_limit')
                        size=max(1,size//2)
                if kind=='want_blob':
                    exact(data,'sha256 missing_chunks');sha=data['sha256'];digest(sha)
                    if sha not in session.blobs:fail('blob_unavailable')
                    if type(data['missing_chunks']) is not list or len(data['missing_chunks'])!=1:fail('chunk_range')
                    gap=data['missing_chunks'][0];exact(gap,'first_index last_index')
                    index=integer(gap['first_index'])
                    if gap['last_index']!=index:fail('chunk_range')
                    group,payload,_=session.blobs[sha]
                    # BlobStore.read_chunk avoids rescanning earlier chunks.
                    chunk=self.blobs.read_chunk(peer,group,sha,index)
                    return [frame('blob_chunk',dict(sha256=sha,index=index,byte_length=len(chunk),chunk_sha256=hashlib.sha256(chunk).hexdigest()))],chunk
                if kind=='blob_verified':
                    exact(data,'sha256');sha=data['sha256']
                    if sha not in session.blobs:fail('blob_unavailable')
                    group,_,_=session.blobs[sha]
                    session.manifests.pop(sha,None)
                    if self.db.fetchone('SELECT 1 FROM sync_transport_cache WHERE group_id=? AND sha256=?',(group,sha)):
                        self._discard(peer,group,sha)
                    return [],None
                if kind=='applied_ack':
                    exact(data,'entries');self.validate_frontier(data['entries'])
                    with self.runtime.internal(),self.db.transaction(immediate=True) as c:
                        old=c.execute('SELECT frontier_json FROM sync_transport_ack WHERE peer_id=? AND pairing_id=?',(peer,self.grants[peer].pairing_id)).fetchone()
                        entries={} if old is None else {(e['stream']['actor_id'],e['stream']['partition']):e for e in parse(old[0].encode())}
                        entries.update({(e['stream']['actor_id'],e['stream']['partition']):e for e in data['entries']})
                        c.execute('INSERT INTO sync_transport_ack VALUES (?,?,?) ON CONFLICT(peer_id) DO UPDATE SET pairing_id=excluded.pairing_id,frontier_json=excluded.frontier_json',(peer,self.grants[peer].pairing_id,encode([entries[key] for key in sorted(entries)]).decode()))
                    self.errors.pop(peer,None)
                    return [],None
                if kind=='changed':
                    exact(data,'streams')
                    if type(data['streams']) is not list:fail('changed')
                    for stream in data['streams']:
                        exact(stream,'actor_id partition');identifier(stream['actor_id'])
                        if stream['partition'] not in self.runtime.stores:fail('changed')
                    if self.changed:self.changed(peer)
                    return [],None
                fail('unsupported_frame')
        except (SyncStorageError,ValueError,TypeError,KeyError):
            self.errors[peer]='exchange_rejected'
            raise

    @staticmethod
    def validate_frontier(entries):
        if type(entries) is not list:fail('frontier')
        seen=set()
        for item in entries:
            exact(item,'stream durable_received applied received_ranges applied_ranges');exact(item['stream'],'actor_id partition')
            key=item['stream']['actor_id'],item['stream']['partition'];identifier(key[0])
            if key[1] not in {'main','learning'} or key in seen:fail('frontier')
            seen.add(key);integer(item['durable_received']);integer(item['applied'])
            if item['applied']>item['durable_received']:fail('frontier')
            complete=[]
            for phase in ('received','applied'):
                high=item['durable_received' if phase=='received' else 'applied'];ranges=item[phase+'_ranges']
                if type(ranges) is not list:fail('frontier')
                normalized=[(1,high)] if high else []
                previous=high
                for r in ranges:
                    exact(r,'first last');integer(r['first'],1);integer(r['last'],r['first'])
                    if r['first']<=previous+1:fail('frontier')
                    previous=r['last'];normalized.append((r['first'],r['last']))
                complete.append(normalized)
            if any(not any(a<=x<=y<=b for a,b in complete[0]) for x,y in complete[1]):fail('frontier')

    def status(self):
        with self.runtime.access():
            return dict(enabled=True,complete_sync_supported=self.complete_sync_supported,device_id=self.device_id,
                peers=[dict(id=peer,connected=any(s.peer==peer for s in self.sessions.values()),
                    applied=next((parse(row[0].encode()) for row in self.db.fetchall('SELECT frontier_json FROM sync_transport_ack WHERE peer_id=? AND pairing_id=?',(peer,self.grants[peer].pairing_id))),[]),
                    error=self.errors.get(peer)) for peer in self.grants])
