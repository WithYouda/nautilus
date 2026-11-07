"""First-import snapshots and staged upgrade backups cannot carry executor bodies."""
from contextlib import closing
import sqlite3

import pytest

from app import harness_journal
from app.initial_import_snapshot import create_initial_import_snapshot, inspect_initial_import_snapshot
from app.initial_import_stage import prepare_initial_import
from test_initial_import_snapshot import source_pair, STAMP


@pytest.mark.parametrize('older_sender', [False, True])
def test_executor_is_removed_from_transfer_and_stage_before_upgrade_backups(tmp_path, monkeypatch, older_sender):
    marker = 'fixture-executor-body-must-not-transfer'
    source = tmp_path / 'snapshot'
    with source_pair(tmp_path, learning_version=58) as (main, learning):
        with learning.transaction() as connection:
            connection.execute('''INSERT INTO learning_harness_run
                (owner_id,id,scope_kind,scope_id,configuration_hash,source_refs_json,host_state_json,created_at,updated_at)
                VALUES ('owner','run','conversation','chat','hash','[]',?,?,?)''', (marker, STAMP, STAMP))
            connection.execute("INSERT INTO learning_harness_event VALUES ('owner','run','core',0,?,'hash')", (marker,))
            connection.execute("INSERT INTO learning_harness_effect VALUES ('owner','run','key','write','hash','applied',?,?,?)",
                               (marker, STAMP, STAMP))
        with monkeypatch.context() as old:
            if older_sender:
                old.setattr(harness_journal, 'discard_imported_execution', lambda connection: None)
            create_initial_import_snapshot(main.database_path, learning.database_path, source)
        assert learning.fetchone('SELECT host_state_json FROM learning_harness_run')[0] == marker
        assert learning.fetchone('SELECT COUNT(*) FROM learning_harness_event')[0] == 1
    before = inspect_initial_import_snapshot(source)
    if not older_sender:
        assert marker.encode() not in (source / 'learning.sqlite3').read_bytes()
    stage = tmp_path / 'stage'
    prepare_initial_import(source, stage, device_id='new-device')
    for path in [stage / 'learning.sqlite3', *(stage / 'backups').rglob('*.sqlite3')]:
        if not path.is_file():
            continue
        assert marker.encode() not in path.read_bytes()
        with closing(sqlite3.connect(path)) as database:
            for table in ('learning_harness_run', 'learning_harness_event', 'learning_harness_effect'):
                assert database.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0
            assert database.execute('SELECT content FROM learning_material_original').fetchone()[0] == b'synthetic-original-bytes'
            assert database.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert inspect_initial_import_snapshot(source) == before
