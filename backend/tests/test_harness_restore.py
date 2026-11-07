"""A domain deletion marker cannot authorize restoring private harness copies."""
from contextlib import closing
import shutil
import sqlite3

import pytest

from app.completion import CompletionService
from app.learning_production import (
    ProductionLearningDatabaseError, _check_purge_receipts,
    create_learning_backup, file_sha256,
)
from app.managed_purge import ManagedPurge
from test_completion import request as completion_request
from test_harness_purge import assert_erased, assert_preserved, journals
from test_learning_domain_schema import learning_database  # noqa: F401
from test_learning_verifications import IDENTITY, create_context, verification_service


def _dump(path):
    with closing(sqlite3.connect(path)) as connection:
        return tuple(connection.iterdump())


def test_restore_rejects_harness_bodies_under_old_running_or_retained_purged_state(learning_database, tmp_path):
    database = learning_database
    context = create_context(database)
    service = CompletionService(verification_service(database, []))
    saved = service.create(IDENTITY, context['delegation_id'], completion_request())
    with journals(database, tmp_path) as seed:
        seed(IDENTITY['id'], 'erased', 'completion', saved['id'], 'RESTORE-HARNESS-PRIVATE')
        seed(IDENTITY['id'], 'unrelated', 'completion', 'unrelated', 'KEEP-UNRELATED-HARNESS')
        original = {
            table: [dict(row) for row in database.fetchall(
                f'SELECT * FROM {table} WHERE owner_id=? AND {key}=?', (IDENTITY['id'], 'erased'))]
            for table, key in (('learning_harness_run', 'id'), ('learning_harness_event', 'run_id'),
                               ('learning_harness_effect', 'run_id'))
        }
        backup, _, _ = create_learning_backup(database.database_path, tmp_path / 'backups', label='harness-restore')
        result = ManagedPurge(service.learning).run(IDENTITY, 'completion', saved['id'],
                                                   lambda: service.purge(IDENTITY, saved['id']))
        assert result['purge']['status'] == 'complete', result['purge']
        assert_erased(database.connection, IDENTITY['id'], 'erased')
        assert_preserved(database.connection, IDENTITY['id'], 'unrelated')
        source_before = tuple(database.connection.iterdump())
        source_hash = file_sha256(database.database_path)

        clean = tmp_path / 'clean-candidate.sqlite3'
        shutil.copyfile(backup, clean)
        clean_before, clean_hash = _dump(clean), file_sha256(clean)
        _check_purge_receipts(database.database_path, clean)
        assert _dump(clean) == clean_before and file_sha256(clean) == clean_hash

        for state in ('running', 'purged'):
            candidate = tmp_path / f'{state}-candidate.sqlite3'
            shutil.copyfile(backup, candidate)
            with closing(sqlite3.connect(candidate)) as connection:
                with connection:
                    row = original['learning_harness_run'][0]
                    restored = {key: value for key, value in row.items() if key not in {'owner_id', 'id'}}
                    restored['state'] = state
                    connection.execute('UPDATE learning_harness_run SET '
                        + ','.join(f'{key}=?' for key in restored) + ' WHERE owner_id=? AND id=?',
                        (*restored.values(), IDENTITY['id'], 'erased'))
                    for table in ('learning_harness_event', 'learning_harness_effect'):
                        for row in original[table]:
                            connection.execute(f'INSERT INTO {table} (' + ','.join(row)
                                + ') VALUES (' + ','.join('?' for _ in row) + ')', tuple(row.values()))
                    assert connection.execute('SELECT purged_at FROM learning_completion WHERE id=?',
                                              (saved['id'],)).fetchone()[0]
            before, candidate_hash = _dump(candidate), file_sha256(candidate)
            with pytest.raises(ProductionLearningDatabaseError, match='private content'):
                _check_purge_receipts(database.database_path, candidate)
            assert _dump(candidate) == before and file_sha256(candidate) == candidate_hash
            assert tuple(database.connection.iterdump()) == source_before
            assert file_sha256(database.database_path) == source_hash
            assert_preserved(database.connection, IDENTITY['id'], 'unrelated')
