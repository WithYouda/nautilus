"""Manual stopwatch and calendar statistics. No inferred or backfilled study time."""
from __future__ import annotations

import calendar
import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .learning_domain import DomainError

UTC = timezone.utc

def instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(UTC)

def zone(value):
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise DomainError('invalid_timezone', 422) from None

def union(intervals):
    merged = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged

class StudyClock:
    def __init__(self, learning):
        self.learning = learning
        self.db = learning.database
        self.now = lambda: datetime.now(UTC)

    def _state(self, owner, now):
        clock = self.db.fetchone('SELECT revision FROM study_clock WHERE owner_id=?', (owner,))
        row = self.db.fetchone("SELECT * FROM study_clock_period WHERE owner_id=? AND execution_device_id='' AND status!='finished'", (owner,))
        period = dict(row) if row else None
        if period:
            intervals = self.db.fetchall('SELECT * FROM study_clock_interval WHERE period_id=? ORDER BY started_at', (period['id'],))
            period['seconds'] = sum((max(instant(i['started_at']), instant(i['ended_at']) if i['ended_at'] else now) - instant(i['started_at'])).total_seconds() for i in intervals)
        return {'revision': clock['revision'] if clock else 0, 'period': period, 'server_now': now.isoformat()}

    def get(self, identity):
        self.learning.principal(identity)
        with self.db.transaction():
            return self._state(identity['id'], self.now())

    def change(self, identity, operation, revision, key):
        self.learning.principal(identity)
        owner = identity['id']
        fingerprint = json.dumps([operation, revision])
        with self.db.transaction(immediate=True) as conn:
            now = self.now()
            stamp = now.isoformat()
            prior = conn.execute('SELECT fingerprint FROM study_clock_request WHERE owner_id=? AND request_key=?', (owner, key)).fetchone()
            if prior:
                if prior['fingerprint'] != fingerprint:
                    raise DomainError('idempotency_conflict', 409)
                return self._state(owner, now)
            state = self._state(owner, now)
            if state['revision'] != revision:
                raise DomainError('version_conflict', 409)
            changed = conn.execute('SELECT changed_at FROM study_clock WHERE owner_id=?', (owner,)).fetchone()
            if changed and instant(changed['changed_at']) > now:
                raise DomainError('clock_regression', 409)
            period = state['period']
            status = period['status'] if period else None
            if (operation == 'start' and status is not None) or (operation == 'pause' and status != 'running') or (operation == 'resume' and status != 'paused') or (operation == 'finish' and status is None):
                raise DomainError('clock_state_conflict', 409)
            if operation == 'start':
                period = {'id': str(uuid.uuid4())}
                conn.execute("INSERT INTO study_clock_period (id,owner_id,status,started_at,finished_at,execution_device_id) VALUES (?,?,'running',?,NULL,'')", (period['id'], owner, stamp))
            if operation in ('start', 'resume'):
                conn.execute('INSERT INTO study_clock_interval VALUES (?,?,?,NULL)', (str(uuid.uuid4()), period['id'], stamp))
                conn.execute("UPDATE study_clock_period SET status='running' WHERE id=? AND owner_id=? AND execution_device_id=''", (period['id'],owner))
            else:
                conn.execute('UPDATE study_clock_interval SET ended_at=? WHERE period_id=? AND ended_at IS NULL', (stamp, period['id']))
                conn.execute("UPDATE study_clock_period SET status=?, finished_at=? WHERE id=? AND owner_id=? AND execution_device_id=''", ('finished' if operation == 'finish' else 'paused', stamp if operation == 'finish' else None, period['id'],owner))
            conn.execute('INSERT INTO study_clock VALUES (?,?,?) ON CONFLICT(owner_id) DO UPDATE SET revision=excluded.revision, changed_at=excluded.changed_at', (owner, revision + 1, stamp))
            conn.execute('INSERT INTO study_clock_request VALUES (?,?,?)', (owner, key, fingerprint))
            return self._state(owner, now)

    def stats(self, identity, kind, anchor, timezone_name, end=None):
        self.learning.principal(identity)
        tz = zone(timezone_name)
        if kind == 'range':
            if end is None or end < anchor or not (1900 <= anchor.year <= end.year <= 9998):
                raise DomainError('invalid_date_range', 422)
            first = anchor; last = end + timedelta(days=1)
        elif kind == 'week':
            first = anchor - timedelta(days=anchor.weekday()); last = first + timedelta(days=7)
        elif kind == 'month':
            first = anchor.replace(day=1); last = first + timedelta(days=calendar.monthrange(first.year, first.month)[1])
        elif kind == 'year':
            first = date(anchor.year, 1, 1); last = date(anchor.year + 1, 1, 1)
        else:
            first = anchor; last = first + timedelta(days=1)
        low = datetime.combine(first, time(), tz).astimezone(UTC)
        high = datetime.combine(last, time(), tz).astimezone(UTC)
        rows = self.db.fetchall("""SELECT i.* FROM study_clock_interval i JOIN study_clock_period p ON p.id=i.period_id
            WHERE p.owner_id=? AND p.status='finished' AND i.ended_at>? AND i.started_at<? ORDER BY i.started_at""", (identity['id'], low.isoformat(), high.isoformat()))
        intervals = union([(max(low, instant(r['started_at'])), min(high, instant(r['ended_at']))) for r in rows])
        count = {'day': 24, 'week': 42, 'month': (last-first).days, 'year': 12, 'range': (last-first).days}[kind]
        bins = [{'seconds': 0.0, 'segments': []} for _ in range(count)]
        # Valid local hour boundaries include both folds and exclude imaginary hours.
        # Offset transitions are additional boundaries for fractional-hour DST changes.
        boundaries = {low, high}
        wall = datetime.combine(first, time())
        while wall < datetime.combine(last, time()):
            for fold in (0, 1):
                candidate = wall.replace(tzinfo=tz, fold=fold).astimezone(UTC)
                if candidate.astimezone(tz).replace(tzinfo=None) == wall and low < candidate < high:
                    boundaries.add(candidate)
            wall += timedelta(hours=1)
        cursor = low
        while cursor < high:
            nxt = min(high, cursor + timedelta(hours=1))
            if cursor.astimezone(tz).utcoffset() != nxt.astimezone(tz).utcoffset():
                left, right = cursor.timestamp(), nxt.timestamp()
                offset = cursor.astimezone(tz).utcoffset()
                while right - left > 1:
                    mid = (left + right) // 2
                    if datetime.fromtimestamp(mid, UTC).astimezone(tz).utcoffset() == offset: left = mid
                    else: right = mid
                boundaries.add(datetime.fromtimestamp(right, UTC))
            cursor = nxt
        points = sorted(boundaries)
        days = set()
        import bisect
        for start, end in intervals:
            cuts = [start, *points[bisect.bisect_right(points, start):bisect.bisect_left(points, end)], end]
            for a, b in zip(cuts, cuts[1:]):
                local = (a + (b-a)/2).astimezone(tz)
                index = local.hour if kind == 'day' else (local.date()-first).days*6+local.hour//4 if kind == 'week' else (local.date()-first).days if kind in ('month', 'range') else local.month-1
                seconds = (b-a).total_seconds()
                bins[index]['seconds'] += seconds
                bins[index]['segments'].append({'start': a.astimezone(tz).isoformat(), 'end': b.astimezone(tz).isoformat(), 'seconds': seconds})
                days.add(local.date())
        return {'kind': kind, 'first': str(first), 'last': str(last), 'timezone': timezone_name, 'span_seconds': (high-low).total_seconds(), 'seconds': sum(b['seconds'] for b in bins), 'days': len(days), 'bins': bins}
