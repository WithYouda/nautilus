"""Android-only first-import review. No active store is overwritten or merged."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import stat
from uuid import uuid4
import zipfile

from .credentials import CredentialStore
from .initial_import_snapshot import inspect_initial_import_snapshot
from .initial_import_stage import prepare_initial_import, InitialImportStageError
from .initial_import_workspace import (active_workspace, review_empty_workspace, activate_initial_import,
    fingerprint_stage, selection)
from .purge_storage import write_json
from .sync_restore import _fsync_dir, _path

PENDING = 'initial-import-pending.json'


def fail(reason):
    raise InitialImportStageError('initial_import_' + reason)


async def _prepare_work(function, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Do not delete a stage while its filesystem worker is still writing it.
        await asyncio.gather(task, return_exceptions=True)
        raise


def extract_bundle(archive, destination):
    destination.mkdir(parents=True, mode=0o700)
    allowed = re.compile(r'(manifest|settings)\.json|nautilus\.sqlite3|learning\.sqlite3|runtime/purge-(nautilus|learning)\.sqlite3/[^/\\]+\.json')
    with zipfile.ZipFile(archive) as bundle:
        files = bundle.infolist()
        names = [entry.filename for entry in files]
        if len(names) != len(set(names)) or any(not allowed.fullmatch(name) for name in names): fail('package_files')
        if any(entry.is_dir() or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
               or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for entry in files): fail('package_files')
        if sum(entry.file_size for entry in files) > shutil.disk_usage(destination).free: fail('storage_full')
        for entry in files:
            target = destination / entry.filename; target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with bundle.open(entry) as source, target.open('xb') as output:
                os.fchmod(output.fileno(), 0o600)
                shutil.copyfileobj(source, output, 1024 * 1024)
    result = inspect_initial_import_snapshot(destination)
    if 'settings' not in result['manifest']: fail('settings_not_reviewed')
    return result['manifest']


def apply_pending_import(base, *, credential_store_factory=CredentialStore, has_drafts=lambda owner: False):
    """Private startup action, after the previous application has fully stopped."""
    base = _path(base); marker = base / PENDING
    if not marker.exists(): return None
    request = json.loads(marker.read_bytes())
    try:
        if (type(request) is not dict or set(request) != {'token', 'digest', 'target'}
                or type(request['token']) is not str or not re.fullmatch('[a-f0-9]{32}', request['token'])): fail('pending_invalid')
        if has_drafts(request['target']['owner_id']): fail('target_drafts')
        stage = base / 'imported-workspaces' / request['token']
        incoming = base / 'incoming-imports' / request['token']
        if incoming.exists(): shutil.rmtree(incoming)
        activate_initial_import(base, stage, stage_digest=request['digest'], target_review=request['target'],
                                credential_store_factory=credential_store_factory)
        return request['token']
    finally:
        marker.unlink(); _fsync_dir(base)


class InitialImportControl:
    def __init__(self, app, base, *, credential_store_factory=CredentialStore, has_drafts=lambda owner: False):
        self.app, self.base = app, _path(base)
        self.factory, self.has_drafts = credential_store_factory, has_drafts
        self.lock = asyncio.Lock()
        self.review = None

    def target(self, identity):
        with self.app.state.materials.workspace_gate.lock:
            result = review_empty_workspace(active_workspace(self.base), credential_store_factory=self.factory)
            if result['owner_id'] != identity['id']: fail('owner')
            if self.has_drafts(identity['id']): fail('target_drafts')
            return result

    async def status(self, identity):
        try:
            await asyncio.to_thread(self.target, identity)
            return {'available': True, 'can_import': True}
        except InitialImportStageError as error:
            return {'available': True, 'can_import': False, 'reason': str(error)}

    def _discard(self):
        if self.review:
            token = self.review['token']
            for path in (self.base / 'incoming-imports' / token, self.base / 'imported-workspaces' / token):
                if path.exists() and path != active_workspace(self.base): shutil.rmtree(path)
            self.review = None

    async def preview(self, identity, upload):
        async with self.lock:
            if (self.base / PENDING).exists(): fail('restart_required')
            target = await asyncio.to_thread(self.target, identity)
            self._discard()
            token = uuid4().hex
            incoming = self.base / 'incoming-imports' / token
            incoming.mkdir(parents=True, mode=0o700)
            archive = incoming / 'data.nautilus'
            stage = self.base / 'imported-workspaces' / token
            try:
                with archive.open('xb') as output:
                    os.fchmod(output.fileno(), 0o600)
                    async for chunk in upload.stream(): output.write(chunk)
                manifest = await _prepare_work(extract_bundle, archive, incoming / 'snapshot')
                archive.unlink()
                prepared = await _prepare_work(prepare_initial_import, incoming / 'snapshot', stage,
                    device_id=target['device_id'], credential_store_factory=self.factory)
                if await asyncio.to_thread(self.target, identity) != target: fail('target_changed')
                self.review = {'token': token, 'digest': prepared['digest'], 'target': target}
                main = manifest['databases']['main']['counts']; learning = manifest['databases']['learning']['counts']
                return {'digest': prepared['digest'], 'conversations': main.get('conversation', 0),
                        'messages': main.get('message', 0), 'originals': prepared['originals'],
                        'material_versions': learning.get('learning_task_material', 0),
                        'plans': main.get('learning_goal', 0) + learning.get('learning_plan', 0),
                        'settings': prepared['settings_count']}
            except BaseException:
                for path in (incoming, stage):
                    if path.exists(): shutil.rmtree(path)
                raise

    async def confirm(self, identity, digest):
        async with self.lock:
            if self.review is None or digest != self.review['digest']: fail('review_changed')
            if await asyncio.to_thread(self.target, identity) != self.review['target']: fail('target_changed')
            stage = self.base / 'imported-workspaces' / self.review['token']
            if await asyncio.to_thread(fingerprint_stage, stage) != digest: fail('stage_changed')
            write_json(self.base / PENDING, self.review)
            token = self.review['token']; self.review = None
            return {'restart_token': token}

    async def cancel(self):
        async with self.lock:
            if (self.base / PENDING).exists(): fail('restart_required')
            self._discard()


def cleanup_import_staging(base):
    base = _path(base); selected = selection(base)
    retained = {selected['workspace'], selected['previous']} if selected else {'business-workspace'}
    for category in ('incoming-imports', 'imported-workspaces'):
        parent = base / category
        if not parent.exists(): continue
        for path in parent.iterdir():
            if re.fullmatch('[a-f0-9]{32}', path.name) and path.relative_to(base).as_posix() not in retained:
                _path(path)
                if path.is_dir(): shutil.rmtree(path)
