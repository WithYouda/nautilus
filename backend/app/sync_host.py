"""Explicit, durable binding of one local dual-store workspace to Sync V3.

This does not start a transport or authorize peers. A trusted native controller
must obtain the user's baseline/settings confirmation before calling confirm,
and must separately collect fresh client inventory before network admission.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import re
from uuid import uuid4

from .sync_baseline import preview as baseline_preview, SCOPES
from .sync_canonical import encode,parse
from .sync_capture import CaptureRuntime
from .sync_keys import load_transport_device_id
from .sync_settings import preview_business_settings
from .sync_sidecar import KEY as IDENTITY_KEY
from .sync_storage import SyncStorageError

KEY='sync-v3-host-binding'


def fail(code):raise SyncStorageError('sync_host_'+code)


def _record(value):
    fields={'schema','phase','workspace_id','actor_id','device_id','owner_mapping','baseline_digest','settings_digest'}
    if type(value) is not dict or set(value)!=fields or type(value['schema']) is not int or value['schema']!=1 or value['phase'] not in {'preparing','active'}:
        fail('invalid_binding')
    if any(type(value[name]) is not str or not value[name].strip() for name in ('workspace_id','actor_id','device_id')):
        fail('invalid_binding')
    owners=value['owner_mapping']
    if (type(owners) is not dict or not owners or any(type(k) is not str or not k.strip() or type(v) is not str or not v.strip() for k,v in owners.items())
            or len(set(owners.values()))!=len(owners)):
        fail('invalid_binding')
    if any(type(value[name]) is not str or re.fullmatch('[a-f0-9]{64}',value[name]) is None for name in ('baseline_digest','settings_digest')):
        fail('invalid_binding')
    return value


@dataclass(frozen=True)
class BindingReview:
    workspace_id:str
    device_id:str
    owner_mapping:dict
    baseline:dict
    settings:dict
    digest:str

    def summary(self):
        return dict(workspace_id=self.workspace_id,owner_mapping=deepcopy(self.owner_mapping),
                    baseline=deepcopy(self.baseline),settings=deepcopy(self.settings),digest=self.digest)


class HostBinding:
    def __init__(self,credentials):self.credentials=credentials

    def load(self):
        raw=self.credentials.get(KEY)
        if raw is None:return None
        try:return _record(parse(raw.encode()))
        except (ValueError,TypeError):fail('invalid_binding')

    def _save(self,value):self.credentials.set(KEY,encode(_record(value)).decode())

    def _owner_scope(self,materials,mapping):
        owners={row[0] for row in materials.conversations.database.fetchall('SELECT id FROM local_identity')}
        if set(mapping)!=owners:fail('owner_scope')

    def review(self,materials,*,workspace_id,owner_mapping):
        gate=materials.workspace_gate
        with gate.lock,self.credentials._lock:
            if self.load() is not None:fail('already_bound')
            if any(db.fetchone("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_identity'")
                   for db in (materials.conversations.database,materials.db)):fail('binding_missing')
            self._owner_scope(materials,owner_mapping)
            device=load_transport_device_id(self.credentials)
            baseline=baseline_preview(materials,workspace_id,device,owner_mapping)
            settings=preview_business_settings(self.credentials,owner_mapping)
            digest=hashlib.sha256(encode([workspace_id,device,owner_mapping,baseline['digest'],settings['digest']])).hexdigest()
            return BindingReview(workspace_id,device,deepcopy(owner_mapping),baseline,settings,digest)

    def confirm(self,materials,review,*,confirmed_digest):
        if not isinstance(review,BindingReview) or type(confirmed_digest) is not str or confirmed_digest!=review.digest:
            fail('confirmation_required')
        gate=materials.workspace_gate
        with gate.lock,self.credentials._lock:
            fresh=self.review(materials,workspace_id=review.workspace_id,owner_mapping=review.owner_mapping)
            if fresh.digest!=confirmed_digest:fail('preview_changed')
            record=dict(schema=1,phase='preparing',workspace_id=fresh.workspace_id,device_id=fresh.device_id,
                        actor_id=uuid4().hex,owner_mapping=fresh.owner_mapping,
                        baseline_digest=fresh.baseline['digest'],settings_digest=fresh.settings['digest'])
            # Commit the exact approved identity before either DB gets sync
            # metadata. A restart can recover a partially installed namespace
            # without inventing a new actor or guessing the owner mapping.
            self._save(record)
            return self._attach(materials,record)

    def resume(self,materials):
        gate=materials.workspace_gate
        with gate.lock,self.credentials._lock:
            record=self.load()
            databases={'main':materials.conversations.database,'learning':materials.db}
            present={name:db.fetchone("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_identity'") is not None for name,db in databases.items()}
            if record is None:
                if any(present.values()):fail('binding_missing')
                return None
            if not self.credentials.has(IDENTITY_KEY):fail('device_identity_missing')
            if load_transport_device_id(self.credentials)!=record['device_id']:fail('device_identity_changed')
            self._owner_scope(materials,record['owner_mapping'])
            for name,db in databases.items():
                if not present[name]:
                    if record['phase']=='active':fail('partition_missing')
                    continue
                row=db.fetchone('SELECT workspace_id,actor_id,device_id,partition FROM sync_identity WHERE singleton=1')
                if row is None or tuple(row)!=(record['workspace_id'],record['actor_id'],record['device_id'],name):fail('partition_binding_changed')
            return self._attach(materials,record)

    def _attach(self,materials,record):
        gate=materials.workspace_gate
        baseline=None
        if record['phase']=='preparing':
            # If the approved capture already committed before a process died,
            # recovery must use its scopes and journals rather than recapture.
            complete=True
            for name,db in (('main',materials.conversations.database),('learning',materials.db)):
                exists=db.fetchone("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_capture_scope'")
                enrolled={row[0] for row in db.fetchall('SELECT kind FROM sync_capture_scope')} if exists else set()
                complete=complete and set(SCOPES[name])<=enrolled
            if not complete:baseline={'digest':record['baseline_digest']}
        runtime=CaptureRuntime(materials,gate=gate,workspace_id=record['workspace_id'],actor_id=record['actor_id'],
            device_id=record['device_id'],owner_mapping=record['owner_mapping'],
            baseline_preview=baseline,baseline_digest=record['baseline_digest'] if baseline else None,
            settings_migration_digest=record['settings_digest'])
        try:
            if record['phase']!='active':
                with runtime.internal():self._save({**record,'phase':'active'})
            return runtime
        except BaseException:
            gate.ready=False
            # close() normally detaches capture and restores ordinary handles.
            # After a committed enrollment that would expose unguarded writes
            # under an uncommitted activation marker. Keep the guards, close
            # the actual handles and recover from the protected intent on boot.
            for db in runtime.databases.values():db.connection.close()
            raise
