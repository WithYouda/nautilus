"""Delayed follow-up source identity survives equal-numbered raw branches."""

from pathlib import Path
import sqlite3

import pytest

from app.coach_sources import source_summary
from app.db import Database
from app.delayed_follow_up import CreateFollowUp, DelayedFollowUpService
from app.learning_domain import DomainError
from app.purge_content import erase
from test_delayed_follow_up import context, answer, schedule  # noqa: F401
from test_evidence_claims import authorize, create_standard_chain
from test_learning_artifact_branches import add_parallel_raw_fact


MIGRATIONS = Path(__file__).parents[1] / "app" / "migrations"


def copy_to_054(source, tmp_path):
    target = Database(tmp_path / "old-054.sqlite3", MIGRATIONS, migration_floor=11, migration_ceiling=54)
    target.connection.execute("PRAGMA foreign_keys=OFF")
    with target.transaction() as connection:
        tables = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name!='schema_migrations'"
        )]
        for table in tables:
            columns = [r[1] for r in connection.execute(f"PRAGMA table_info({table})")]
            connection.executemany(
                f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                [tuple(r) for r in source.fetchall(f"SELECT {','.join(columns)} FROM {table}")],
            )
    target.connection.execute("PRAGMA foreign_keys=ON")
    assert target.fetchall("PRAGMA foreign_key_check") == []
    return target


def test_054_to_055_pins_unique_source_and_preserves_all_old_rows(context, tmp_path):
    service, identity, chain, clock, item, create = context
    item, attempt_id, _ = answer(service, identity, item)
    service.check(identity, item['id'], attempt_id)
    service.reveal(identity, item['id'], attempt_id)
    old = copy_to_054(service.db, tmp_path)
    snapshots = {}
    for table, in old.connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        columns = [r[1] for r in old.connection.execute(f"PRAGMA table_info({table})")]
        snapshots[table] = (columns, [tuple(r) for r in old.fetchall(f"SELECT * FROM {table}")])
    old.migration_ceiling = 55
    old._migrate(MIGRATIONS)
    for table, (columns, before) in snapshots.items():
        actual = [tuple(r) for r in old.fetchall(f"SELECT {','.join(columns)} FROM {table}")]
        assert (actual[:-1] if table == 'schema_migrations' else actual) == before
    row = old.fetchone('SELECT * FROM learning_delayed_follow_up WHERE id=?', (item['id'],))
    assert row['source_fact_event_id'] == chain['artifact']['event_id']
    assert old.fetchall('PRAGMA foreign_key_check') == []
    assert old.fetchone('PRAGMA foreign_keys')[0] == 1
    with pytest.raises(sqlite3.IntegrityError):
        old.connection.execute('UPDATE learning_delayed_follow_up SET source_fact_event_id=? WHERE id=?', ('missing-fact', item['id']))
    # Retained legacy fingerprints accept the original optional-pin request.
    from app.learning_service import LearningService
    retried = DelayedFollowUpService(LearningService(old), clock=lambda: clock[0]).create(identity, item['outcome_id'], create)
    assert retried['id'] == item['id'] and retried['source_fact_event_id'] == chain['artifact']['event_id']
    old.close()


@pytest.mark.parametrize('invalid_source', ['missing', 'ambiguous'])
def test_055_backfill_rejects_missing_or_ambiguous_source_atomically(context, tmp_path, invalid_source):
    service, identity, chain, _, item, _ = context
    old = copy_to_054(service.db, tmp_path)
    if invalid_source == 'missing':
        old.connection.execute('UPDATE learning_delayed_follow_up SET source_content_version=99 WHERE id=?', (item['id'],))
    else:
        from app.core.learning import LearningCore
        add_parallel_raw_fact(LearningCore(old), chain['artifact'], 1, 'Parallel old source')
    schema_before = [tuple(r) for r in old.fetchall('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name')]
    rows_before = [tuple(r) for r in old.fetchall('SELECT * FROM learning_delayed_follow_up')]
    facts_before = [tuple(r) for r in old.fetchall('SELECT * FROM learning_event')]
    old.migration_ceiling = 55
    with pytest.raises(sqlite3.IntegrityError):
        old._migrate(MIGRATIONS)
    assert old.fetchone('PRAGMA foreign_keys')[0] == 1
    assert old.fetchall('PRAGMA foreign_key_check') == []
    assert [tuple(r) for r in old.fetchall('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY name')] == schema_before
    assert [tuple(r) for r in old.fetchall('SELECT * FROM learning_delayed_follow_up')] == rows_before
    assert [tuple(r) for r in old.fetchall('SELECT * FROM learning_event')] == facts_before
    assert not old.fetchone("SELECT 1 FROM schema_migrations WHERE version='055_delayed_source_fact'")
    old.close()


def test_followup_api_requires_exact_fact_for_ambiguous_numeric_version(client):
    identity = authorize(client)
    chain = create_standard_chain(client)
    learning = client.app.state.learning
    source_id = chain['artifact']['id']
    fact = add_parallel_raw_fact(learning.core, chain['artifact'], 1, 'Parallel selected source')
    url = f"/api/learning/outcomes/{chain['standard']['outcome_id']}/delayed-follow-ups"
    sources = client.get(url).json()['sources']
    assert {r['fact_event_id'] for r in sources if r['artifact_id'] == source_id} == {fact, chain['artifact']['event_id']}
    payload = dict(source_artifact_id=source_id, source_content_version=1, request_key='ambiguous-create')
    rejected = client.post(url, json=payload)
    assert rejected.status_code == 409
    assert rejected.json()['detail']['kind'] == 'artifact_version_ambiguous'
    assert not learning.database.fetchone('SELECT 1 FROM learning_delayed_follow_up')
    assert client.post(url, json={**payload, 'source_fact_event_id': 'missing-fact'}).status_code == 409

    # The unselected historical branch is independently usable. An erased sibling
    # must not determine its availability through an arbitrary numeric lookup.
    with learning.database.transaction() as c:
        c.execute('''UPDATE learning_raw_artifact SET content=NULL,content_hash=NULL,purged_at=?
            WHERE owner_id=? AND artifact_id=? AND fact_event_id=?''',
            ('2026-10-27T00:00:00Z', identity['id'], source_id, chain['artifact']['event_id']))
    created = client.post(url, json={**payload, 'source_fact_event_id': fact})
    assert created.status_code == 200
    item = created.json()
    assert item['source_fact_event_id'] == fact and item['available'] is True
    service = DelayedFollowUpService(learning, clock=lambda: '2026-09-26T15:55:00Z')
    item, attempt_id, _ = answer(service, identity, item)
    service.check(identity, item['id'], attempt_id)
    item = schedule(service, identity, item)
    source = source_summary(learning.database.connection, identity['id'], dict(
        kind='delayed_follow_up', id=item['id'], revision=len(item['history'])+1,
    ))
    assert source is not None
    before_events = [tuple(r) for r in learning.database.fetchall('SELECT * FROM learning_event')]
    with learning.database.transaction() as c:
        erase(c, identity['id'], 'artifact', source_id, '2026-10-27T01:00:00Z')
    purged = service.get(identity, item['id'])
    assert purged['source_fact_event_id'] == fact and purged['status'] == 'purged'
    assert purged['available'] is False
    assert all(r['purged_at'] for r in learning.database.fetchall('SELECT purged_at FROM learning_raw_artifact WHERE artifact_id=?', (source_id,)))
    assert [tuple(r) for r in learning.database.fetchall('SELECT * FROM learning_event')] == before_events
    assert learning.database.fetchall('PRAGMA foreign_key_check') == []


def test_existing_optional_pin_retry_retains_original_fact_after_fork(context):
    service, identity, chain, _, item, payload = context
    fact = item['source_fact_event_id']
    add_parallel_raw_fact(service.learning.core, chain['artifact'], 1, 'Later offline sibling')
    retried = service.create(identity, item['outcome_id'], payload)
    assert retried['id'] == item['id'] and retried['source_fact_event_id'] == fact
    with pytest.raises(DomainError, match='artifact_version_ambiguous'):
        service.create(identity, item['outcome_id'], payload.model_copy(update={'request_key': 'new-request'}))
