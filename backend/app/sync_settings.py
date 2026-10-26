"""Transactional business preferences with a recoverable credential-file split.

Only filtered business values enter SQLite. Device service secrets stay in the
existing protected CredentialStore file. A durable SQL intent and a protected,
fsynced replacement file bridge the one unavoidable file/SQLite commit boundary.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from copy import deepcopy
from uuid import uuid4

from .sync_canonical import encode, parse, normalize_revision
from .sync_storage import SyncStorageError
from .sync_settings_codec import family_of, split_settings, merge_settings, validate_business

KIND='business_setting'


def preview_business_settings(credentials,owner_mapping,*,migrated_keys=()):
    """Local review token only; never return the credential-bearing values."""
    changes=[]
    with credentials._lock:
        for key,raw in sorted(credentials._load().items()):
            family=family_of(key)
            if family is None or key in migrated_keys:
                continue
            if key[len(family)+1:] not in owner_mapping:
                _fail('owner_unmapped')
            business,local=split_settings(key,parse(raw.encode()))
            changes.append([key,business,local])
    return {'digest':hashlib.sha256(encode(changes)).hexdigest(),'families':[family_of(k) for k,_,_ in changes],'count':len(changes)}


def _fail(code):
    raise SyncStorageError('sync_settings_'+code)


def _merge_local(old,new):
    result=deepcopy(old)
    for key,value in new.items():
        result[key]=_merge_local(result[key],value) if isinstance(value,dict) and isinstance(result.get(key),dict) else deepcopy(value)
    return result


def validate_payload(revision,body):
    r=normalize_revision(revision)
    if r['kind']!=KIND or r['schema_version']!=1 or r['operation'] not in {'put','resolve'} or r['refs'] or r['lineage']:
        _fail('unsupported')
    if type(body) is not dict or set(body)!={'id','owner_id','family','value'}:
        _fail('payload_fields')
    if type(body['owner_id']) is not str or not body['owner_id'] or body['id']!=body['family']+':'+body['owner_id'] or r['object_id']!=body['id']:
        _fail('owner_identity')
    validate_business(body['family'],body['value'])
    raw=encode(body)
    if r['payload']!=dict(sha256=hashlib.sha256(raw).hexdigest(),byte_length=len(raw),codec='json'):
        _fail('payload_digest')


def required_blobs(revision,body):
    validate_payload(revision,body)
    return []


def project(c,revision,body,local_owner,read_blob,*,cipher):
    validate_payload(revision,body)
    if not c.in_transaction:
        _fail('transaction_required')
    if not c.execute('SELECT 1 FROM local_identity WHERE id=?',(local_owner,)).fetchone():
        _fail('owner_missing')
    raw=encode(body['value'])
    old=c.execute('SELECT content_cipher FROM sync_business_setting WHERE owner_id=? AND family=?',(local_owner,body['family'])).fetchone()
    if old and cipher.open(old[0])==raw:
        return
    c.execute('INSERT INTO sync_business_setting VALUES (?,?,?) ON CONFLICT(owner_id,family) DO UPDATE SET content_cipher=excluded.content_cipher',
              (local_owner,body['family'],cipher.seal(raw)))


class BusinessSettings:
    def __init__(self,runtime):
        self.runtime=runtime
        self.db=runtime.databases['main'];self.cipher=runtime.stores['main'].cipher
        self.credentials=runtime.materials.conversations.credentials
        self.old_lock=self.credentials._lock
        self.fault=lambda _:None

    def handles(self,key):
        return family_of(key) is not None

    def require_access(self):
        if not self.runtime.internal_active:
            self.runtime.require_ready()

    def _parts(self,key):
        family=family_of(key)
        if family is None:
            _fail('family')
        owner=key[len(family)+1:]
        if owner not in self.runtime.owner_mapping:
            _fail('owner_unmapped')
        return owner,family

    def _business(self,owner,family):
        row=self.db.fetchone('SELECT content_cipher FROM sync_business_setting WHERE owner_id=? AND family=?',(owner,family))
        return parse(self.cipher.open(row[0])) if row else None

    def _local(self,key,family):
        raw=self.credentials._load().get(key)
        if raw is not None:
            return parse(raw.encode())
        if family=='search-settings':
            # Existing host defaults, with no provider/secret invented.
            return {'revision':0,'selected_service_id':None,'timeout_seconds':30,'services':[]}
        return {'requests':{}} if family in {'adaptive-learning','persona-profiles'} else {}

    def get(self,key):
        with self.runtime.access():
            owner,family=self._parts(key);business=self._business(owner,family)
            if business is None:
                return None
            return encode(merge_settings(key,business,self._local(key,family))).decode()

    def names(self):
        self.require_access()
        return [family+':'+owner for owner,family in self.db.fetchall('SELECT owner_id,family FROM sync_business_setting')]

    def set(self,key,raw):
        with self.runtime.access():
            owner,family=self._parts(key)
            business,local=split_settings(key,parse(raw.encode()))
            local=_merge_local(self._local(key,family),local)
            # Validate both halves before writing either durable store.
            merge_settings(key,business,local)
            data=dict(self.credentials._load());data[key]=encode(local).decode()
            self._commit(data,[(owner,family,business)])

    def delete(self,key):
        self.require_access();self._parts(key)
        _fail('delete_requires_explicit_version')

    def _file_hash(self,path):
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ''

    def _path(self,token):
        if type(token) is not str or not re.fullmatch('[a-f0-9]{32}',token):
            _fail('plan_identity')
        return self.credentials.credentials_dir / ('.sync-business-'+token+'.enc')

    def _stage(self,data):
        credentials=self.credentials
        credentials._ensure_dir()
        token=uuid4().hex;path=self._path(token)
        blob=credentials._load_fernet().encrypt(json.dumps(data,ensure_ascii=False).encode())
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as handle:
            handle.write(blob);handle.flush();os.fsync(handle.fileno())
        credentials._fsync_dir()
        return token,self._file_hash(credentials.store_path),hashlib.sha256(blob).hexdigest()

    def _promote(self,plan):
        token,previous,wanted=tuple(plan);path=self._path(token)
        current=self._file_hash(self.credentials.store_path)
        if current!=wanted:
            if current!=previous or self._file_hash(path)!=wanted:
                _fail('credential_file_changed')
            # Check authenticated ciphertext before replacing the old store.
            parsed=parse(self.credentials._load_fernet().decrypt(path.read_bytes()))
            if type(parsed) is not dict or any(type(k) is not str or type(v) is not str for k,v in parsed.items()):
                _fail('credential_file_invalid')
            os.replace(path,self.credentials.store_path);self.credentials._fsync_dir()
        self.credentials._cache=None
        self.fault('settings_file_promoted')
        with self.runtime.internal(),self.db.transaction(immediate=True) as c:
            c.execute('DELETE FROM sync_settings_file_plan WHERE token=?',(token,))
        path.unlink(missing_ok=True)

    def _commit(self,data,updates):
        if getattr(self.runtime,'source_units',None) is not None and self.runtime.source_units.active:
            _fail('nested_source_unit')
        plan=self._stage(data);committed=False;was_ready=self.runtime.gate.ready
        try:
            self.fault('settings_file_prepared')
            with self.db.transaction(immediate=True) as c:
                c.execute('INSERT INTO sync_settings_file_plan VALUES (?,?,?)',plan)
                for owner,family,business in updates:
                    current=c.execute('SELECT content_cipher FROM sync_business_setting WHERE owner_id=? AND family=?',(owner,family)).fetchone()
                    raw=encode(business)
                    if current and self.cipher.open(current[0])==raw:
                        continue
                    c.execute('INSERT INTO sync_business_setting VALUES (?,?,?) ON CONFLICT(owner_id,family) DO UPDATE SET content_cipher=excluded.content_cipher',(owner,family,self.cipher.seal(raw)))
                if self.runtime.internal_active:
                    self.runtime.capture('main',c)
            committed=True
            self.runtime.gate.ready=False
            self.fault('settings_database_committed')
            with self.runtime.internal():
                self._promote(plan)
            self.runtime.gate.ready=was_ready
        finally:
            if not committed:
                self._path(plan[0]).unlink(missing_ok=True)

    def preview_migration(self):
        migrated={family+':'+owner for owner,family in self.db.fetchall('SELECT owner_id,family FROM sync_business_setting')}
        return preview_business_settings(self.credentials,self.runtime.owner_mapping,migrated_keys=migrated)

    def attach(self,approved_digest=None):
        with self.runtime.internal():
            self.runtime.gate.ready=False
            self.recover()
            preview=self.preview_migration()
            if preview['count']:
                if approved_digest!=preview['digest']:
                    _fail('migration_preview_required')
                data=dict(self.credentials._load());updates=[]
                for key,raw in list(data.items()):
                    family=family_of(key)
                    if family is None:
                        continue
                    owner,_=self._parts(key)
                    if self._business(owner,family) is None:
                        business,local=split_settings(key,parse(raw.encode()))
                        data[key]=encode(local).decode();updates.append((owner,family,business))
                self._commit(data,updates)
            self.credentials._lock=self.runtime.gate.lock
            self.credentials.sync_settings=self

    def recover(self):
        for plan in self.db.fetchall('SELECT * FROM sync_settings_file_plan ORDER BY token'):
            self._promote(plan)
        # Files with no committed intent never changed the old credential file.
        for path in self.credentials.credentials_dir.glob('.sync-business-*.enc'):
            token=path.name[len('.sync-business-'):-len('.enc')]
            if re.fullmatch('[a-f0-9]{32}',token) and not self.db.fetchone('SELECT 1 FROM sync_settings_file_plan WHERE token=?',(token,)):
                path.unlink()

    def close(self):
        self.credentials.sync_settings=None
        self.credentials._lock=self.old_lock

    def capture(self,c,group,identifier):
        owner,family=json.loads(identifier)
        body=self._business(owner,family)
        if body is None:
            _fail('deleted_without_version')
        portable=self.runtime.owner_mapping[owner]
        object_id=family+':'+portable
        return self.runtime._record('main',c,group,owner,KIND,object_id,dict(id=object_id,family=family,value=body))
