"""Device-local profile index. The original workspace stays at its original path."""
from __future__ import annotations

import asyncio
import fcntl
import json
import re
import secrets
import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from starlette.responses import JSONResponse

from .auth import AuthService, utc_now, utc_string
from .config import Settings
from .db import Database
from .learning_storage import open_learning_database
from .purge_storage import write_json
from .study_clock import instant, union, zone


BUSY = '当前有进行中的任务，请等待完成后再切换用户。'


@contextmanager
def read_database(path, *, inactive=False):
    wal = path.with_name(path.name + '-wal')
    if inactive and wal.is_file() and wal.stat().st_size:
        # A crash can leave committed pages in a closed workspace's WAL.
        # Let SQLite reconstruct its shared memory only in a private copy.
        with TemporaryDirectory(prefix='nautilus-dossier-') as temporary:
            snapshot = Path(temporary) / path.name
            shutil.copyfile(path, snapshot)
            shutil.copyfile(wal, snapshot.with_name(wal.name))
            with read_database(snapshot) as db:
                yield db
        return
    options = '?mode=ro&immutable=1' if inactive or not wal.exists() else '?mode=ro'
    with closing(sqlite3.connect(path.resolve().as_uri() + options, uri=True)) as db:
        db.row_factory = sqlite3.Row
        yield db


def resolve_active_data_dir(root_dir, *, default_dir=None):
    root = Path(root_dir).resolve()
    selected = active_profile_id(root)
    return profile_directory(root, selected, default_dir=default_dir)


def active_profile_id(root):
    path = Path(root) / 'profiles.json'
    if not path.exists():
        return 'default'
    value = json.loads(path.read_bytes())
    if value['version'] != 1:
        raise ValueError('无法读取用户列表。')
    selected = value['active_profile_id']
    if not any(row['id'] == selected for row in value['profiles']):
        raise ValueError('找不到当前用户。')
    return selected


def profile_directory(root, profile_id, *, default_dir=None):
    if profile_id == 'default':
        return Path(default_dir or root)
    if not re.fullmatch(r'p_[0-9a-f]{12}', profile_id):
        raise ValueError('无效的用户标识。')
    path = Path(root) / 'profiles' / profile_id
    if path.resolve() != path:
        raise ValueError('无效的用户目录。')
    return path


def set_display_name(database, name):
    with database.transaction() as conn:
        conn.execute('UPDATE local_identity SET display_name=?,updated_at=? WHERE display_name<>?',
                     (name, utc_string(utc_now()), name))


class ProfileWorkspaces:
    def __init__(self, settings: Settings, root=None):
        self.default = settings
        self.root = Path(root or settings.data_dir).resolve()
        self.path = self.root / 'profiles.json'

    def settings(self, profile_id):
        path = profile_directory(self.root, profile_id, default_dir=self.default.data_dir)
        return self.default.for_workspace(path)

    @contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.root / '.profiles.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.exists():
                data = json.loads(self.path.read_bytes())
                if data['version'] != 1:
                    raise ValueError('无法读取用户列表。')
            else:
                identity = None
                if self.default.database_path.is_file():
                    with read_database(self.default.database_path) as db:
                        if db.execute("SELECT 1 FROM sqlite_master WHERE name='local_identity'").fetchone():
                            identity = db.execute('SELECT display_name,created_at FROM local_identity LIMIT 1').fetchone()
                name, created = identity or ('本地学习者', utc_string(utc_now()))
                data = dict(version=1, active_profile_id='default', profiles=[
                    dict(id='default', name=name, relative_dir='.', created_at=created)])
                write_json(self.default.data_dir / 'runtime' / 'profile-name.json', name)
                write_json(self.path, data)
            yield data

    @staticmethod
    def find(data, profile_id):
        for item in data['profiles']:
            if item['id'] == profile_id:
                return item
        raise HTTPException(404, '找不到这个用户。')

    @staticmethod
    def name(data, name, except_id=None):
        name = name.strip()
        if not 1 <= len(name) <= 24:
            raise HTTPException(422, '用户名须为 1 至 24 个字。')
        if any(p['name'] == name and p['id'] != except_id for p in data['profiles']):
            raise HTTPException(409, '用户名已存在。')
        return name

    def create(self, name):
        with self.locked() as data:
            name = self.name(data, name)
            profile_id = 'p_' + secrets.token_hex(6)
            settings = self.settings(profile_id)
            settings.data_dir.mkdir(parents=True, mode=0o700)
            try:
                settings.credentials_dir.mkdir(parents=True, mode=0o700)
                (settings.data_dir / 'materials').mkdir(mode=0o700)
                with closing(Database(settings.database_path, settings.migrations_dir)) as db:
                    identity = AuthService(db, settings.session_ttl_seconds).ensure_local_identity()
                    set_display_name(db, name)
                with closing(open_learning_database(settings.learning_database_path)) as learning:
                    from .learning_service import LearningService
                    LearningService(learning).principal({**identity, 'display_name': name})
                item = dict(id=profile_id, name=name, relative_dir='profiles/' + profile_id,
                            created_at=identity['created_at'])
                write_json(settings.data_dir / 'runtime' / 'profile-name.json', name)
                data['profiles'].append(item)
                write_json(self.path, data)
            except BaseException:
                # os.replace may already have succeeded before a directory fsync error.
                if not any(p['id'] == profile_id for p in json.loads(self.path.read_bytes())['profiles']):
                    shutil.rmtree(settings.data_dir)
                raise
            return item

    def rename(self, profile_id, name, state):
        with self.locked() as data:
            item = self.find(data, profile_id)
            name = self.name(data, name, except_id=profile_id)
            previous = item['name']
            if previous != name:
                item['name'] = name
                write_json(self.path, data)
                if profile_id == state.profile_id:
                    try:
                        set_display_name(state.database, name)
                    except Exception:
                        item['name'] = previous
                        write_json(self.path, data)
                        raise
                    write_json(state.settings.data_dir / 'runtime' / 'profile-name.json', name)
            return self.describe(item, state.profile_id)

    def apply_registered_name(self, profile_id, database):
        # Preserve lazy single-user startup and existing imported identities.
        if not self.path.exists():
            return
        with self.locked() as data:
            item = self.find(data, profile_id)
            identity = database.fetchone('SELECT display_name,created_at FROM local_identity LIMIT 1')
            checkpoint = self.settings(profile_id).data_dir / 'runtime' / 'profile-name.json'
            applied = json.loads(checkpoint.read_bytes()) if checkpoint.exists() else None
            replaced = profile_id == 'default' and item['created_at'] != identity['created_at']
            if replaced or applied == item['name']:
                # Sync can update display_profile between launches. A previous
                # local name must never overwrite that incoming revision.
                if identity['display_name'] != item['name'] or replaced:
                    if not any(p['id'] != profile_id and p['name'] == identity['display_name'] for p in data['profiles']):
                        item['name'] = identity['display_name']
                    item['created_at'] = identity['created_at']
                    write_json(self.path, data)
            elif identity['display_name'] != item['name']:
                set_display_name(database, item['name'])
            if applied != item['name']:
                write_json(checkpoint, item['name'])

    def select(self, profile_id, *, previous):
        with self.locked() as data:
            self.find(data, profile_id)
            if data['active_profile_id'] != previous:
                raise HTTPException(409, '当前用户已变更。')
            data['active_profile_id'] = profile_id
            write_json(self.path, data)

    def describe(self, item, active):
        settings = self.settings(item['id'])
        inactive = item['id'] != active
        with read_database(settings.database_path, inactive=inactive) as db:
            identity = db.execute('SELECT * FROM local_identity LIMIT 1').fetchone()
            owner = identity['id']
            topic = db.execute('''SELECT title FROM learning_goal WHERE identity_id=? AND deleted_at IS NULL
                                  ORDER BY updated_at DESC,id LIMIT 1''', (owner,)).fetchone()
        tz = zone(identity['timezone'])
        start = instant(identity['created_at']).astimezone(tz).date()
        sessions = set()
        intervals = []
        with read_database(settings.learning_database_path or settings.data_dir / 'learning.sqlite3', inactive=inactive) as db:
            for row in db.execute('''SELECT p.id,i.started_at,i.ended_at FROM study_clock_period p
                    JOIN study_clock_interval i ON i.period_id=p.id
                    WHERE p.owner_id=? AND p.status='finished' AND i.ended_at IS NOT NULL''', (owner,)):
                begin, end = instant(row[1]), instant(row[2])
                if end > begin:
                    intervals.append((begin, end))
                    sessions.add(row[0])
        days = set()
        seconds = 0
        for begin, end in union(intervals):
            seconds += (end - begin).total_seconds()
            day = begin.astimezone(tz).date()
            last = (end - timedelta(microseconds=1)).astimezone(tz).date()
            while day <= last:
                days.add(day)
                day += timedelta(days=1)
        dossier = dict(started_date=start.strftime('%Y.%m.%d'),
                       days_since_start=max(0, (utc_now().astimezone(tz).date() - start).days),
                       total_minutes=int(seconds // 60), active_days=len(days), session_count=len(sessions),
                       daily_avg_minutes=int(seconds / 60 / len(days) + 0.5) if days else 0,
                       top_topic=topic[0] if topic else '尚未记录')
        return dict(id=item['id'], name=item['name'], is_active=item['id'] == active,
                    created_at=item['created_at'], dossier=dossier)

    def listing(self):
        with self.locked() as data:
            active = data['active_profile_id']
            profiles = data['profiles']
        return dict(active_profile_id=active, profiles=[self.describe(p, active) for p in profiles])


class ProfileRequests:
    """Count whole ASGI exchanges, including streams, before relinquishing a workspace."""
    def __init__(self, app, state):
        self.app = app
        self.state = state

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        if self.state.profile_changing:
            if scope['type'] == 'websocket':
                return await send({'type': 'websocket.close', 'code': 1012})
            return await JSONResponse({'detail': '正在切换用户。'}, status_code=409)(scope, receive, send)
        if scope['type'] == 'websocket':
            task = asyncio.create_task(self.app(scope, receive, send))
            self.state.profile_sockets.add(task)
            try:
                await task
            except asyncio.CancelledError:
                if not self.state.profile_changing:
                    raise
                await send({'type': 'websocket.close', 'code': 1012})
            finally:
                self.state.profile_sockets.discard(task)
            return
        self.state.profile_requests += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.state.profile_requests -= 1


def require_idle(app):
    from .generation_activity import current
    state = app.state
    if (state.profile_requests > 1 or state.profile_changing or current(app) or state.python_execution.jobs
            or any(not t.done() for t in state.material_ocr.tasks.values())
            or any(not t.done() for t in state.ai_runs._title_tasks)):
        raise HTTPException(409, BUSY)
    initial_import = getattr(state, 'initial_import', None)
    if initial_import:
        from .initial_import_control import PENDING
        if initial_import.lock.locked() or (initial_import.base / PENDING).exists():
            raise HTTPException(409, BUSY)
    purges = getattr(state.sync_capture, 'purges', None)
    if purges:
        if not purges._operation.acquire(blocking=False):
            raise HTTPException(409, BUSY)
        purges._operation.release()


async def claim_switch(app):
    require_idle(app)
    state = app.state
    state.profile_changing = True
    # Timer subscriptions are passive readers and can reconnect after reloading.
    sockets = tuple(state.profile_sockets)
    for task in sockets:
        task.cancel()
    if sockets:
        await asyncio.gather(*sockets, return_exceptions=True)
