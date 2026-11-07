"""Whole legacy-pair staging leaves the original and any active target untouched."""
from contextlib import closing
import hashlib
import json
import sqlite3

import pytest

from app.initial_import_snapshot import create_initial_import_snapshot, inspect_initial_import_snapshot
from app.initial_import_stage import prepare_initial_import, validate_initial_import_pair, InitialImportStageError
from app.learning_production import ProductionLearningDatabaseError
from app.purge_storage import receipt_path, write_json
from test_initial_import_snapshot import source_pair, STAMP


def snapshot(tmp_path, *, corrupt=None):
    with source_pair(tmp_path) as (main, learning):
        for db in (main, learning):
            with db.transaction() as c:
                c.execute("INSERT INTO sessions(id,identity_id,token_hash,created_at,expires_at) VALUES ('old-session','owner','old-cookie-hash',?,?)", (STAMP, STAMP))
        with learning.transaction() as c:
            c.execute("INSERT INTO study_clock_period VALUES ('old-clock','owner','running',?,NULL)", (STAMP,))
            c.execute("INSERT INTO study_clock_interval VALUES ('old-interval','old-clock',?,NULL)", (STAMP,))
            c.execute("INSERT INTO learning_coach_settings VALUES ('owner',1,1,'UTC',1,2,30,0,?)", (STAMP,))
            c.execute("INSERT INTO learning_coach_reminder_settings VALUES ('owner',1,?,?)", (json.dumps({'enabled': True, 'browser_enabled': True, 'timezone': 'UTC'}), STAMP))
            if corrupt == 'original': c.execute("UPDATE learning_material_original SET sha256=?", ('0' * 64,))
            if corrupt == 'scope': c.execute("UPDATE learning_task_material SET scope_id='missing-chat'")
            if corrupt == 'purge':
                c.execute("UPDATE learning_task_material SET purged_at=?", (STAMP,))
                # Simulate a backup carrying a cleared version but restored bytes.
                c.execute("UPDATE learning_material_original SET content=X'616263',sha256=?", (hashlib.sha256(b'abc').hexdigest(),))
        root = tmp_path / 'snapshot'
        create_initial_import_snapshot(main.database_path, learning.database_path, root)
    return root


def test_stage_upgrades_pair_preserves_original_and_keeps_old_execution_remote(tmp_path):
    source = snapshot(tmp_path)
    before = inspect_initial_import_snapshot(source)
    target = tmp_path / 'current-phone-workspace'
    target.mkdir(); (target / 'untouched').write_text('current data')
    stage = tmp_path / 'stage'
    report = prepare_initial_import(source, stage, device_id='new-android-device')
    assert report['upgrade_status'] == 'upgraded' and report['originals'] == 1
    assert report['source_device_id'] == 'old-device'
    assert inspect_initial_import_snapshot(source) == before
    assert (target / 'untouched').read_text() == 'current data'
    for filename in ('nautilus.sqlite3', 'learning.sqlite3'):
        with closing(sqlite3.connect(stage / filename)) as db:
            assert db.execute('SELECT count(*) FROM sessions').fetchone()[0] == 0
            assert db.execute('SELECT device_id FROM local_identity').fetchone()[0] == 'new-android-device'
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    with closing(sqlite3.connect(stage / 'learning.sqlite3')) as db:
        assert db.execute('SELECT count(*) FROM schema_migrations').fetchone()[0] == 48
        assert db.execute('SELECT content FROM learning_material_original').fetchone()[0] == b'synthetic-original-bytes'
        assert db.execute('SELECT status,execution_device_id FROM study_clock_period').fetchone() == ('running', 'old-device')
        assert db.execute('SELECT ended_at FROM study_clock_interval').fetchone()[0] is None
        assert db.execute('SELECT enabled FROM learning_coach_settings').fetchone()[0] == 0
        reminders = json.loads(db.execute('SELECT settings_json FROM learning_coach_reminder_settings').fetchone()[0])
        assert reminders == {'enabled': False, 'browser_enabled': False, 'timezone': 'UTC'}
    assert len(list((stage / 'backups' / 'initial-import').glob('*.sqlite3'))) == 2
    assert validate_initial_import_pair(stage) == {'owner_id': 'owner', 'originals': 1}


@pytest.mark.parametrize('corrupt', ['original', 'scope', 'purge'])
def test_rejected_candidate_never_leaves_a_ready_stage_or_changes_snapshot(tmp_path, corrupt):
    source = snapshot(tmp_path, corrupt=corrupt)
    before = inspect_initial_import_snapshot(source)
    with pytest.raises(InitialImportStageError):
        prepare_initial_import(source, tmp_path / 'stage', device_id='new-android-device')
    assert not (tmp_path / 'stage').exists()
    assert inspect_initial_import_snapshot(source) == before


def test_existing_destination_is_never_replaced(tmp_path):
    source = snapshot(tmp_path)
    target = tmp_path / 'phone'
    target.mkdir(); (target / 'existing').write_bytes(b'keep')
    with pytest.raises(InitialImportStageError, match='destination_exists'):
        prepare_initial_import(source, target, device_id='new-android-device')
    assert (target / 'existing').read_bytes() == b'keep'


def test_coach_purge_receipt_checks_both_databases_and_refuses_restored_text(tmp_path):
    source = snapshot(tmp_path)
    stage = tmp_path / 'stage'
    prepare_initial_import(source, stage, device_id='new-android-device')
    with closing(sqlite3.connect(stage / 'learning.sqlite3')) as db, db:
        db.execute("INSERT INTO learning_coach_conversation VALUES ('owner','chat',1,?,?,?)", (STAMP, STAMP, STAMP))
    with closing(sqlite3.connect(stage / 'nautilus.sqlite3')) as db, db:
        db.execute("UPDATE conversation SET title='学习教练',title_source='placeholder',title_generation_status='idle',deleted_at=?", (STAMP,))
        db.execute("UPDATE message SET content='',reasoning_content='',status='canceled'")
    write_json(receipt_path(stage / 'learning.sqlite3', 'owner', 'coach_conversation', 'chat'),
               dict(kind='coach_conversation', owner='owner', object_id='chat', status='complete', updated_at=STAMP))
    assert validate_initial_import_pair(stage)['owner_id'] == 'owner'
    with closing(sqlite3.connect(stage / 'learning.sqlite3')) as db, db:
        db.execute('''INSERT INTO learning_harness_run(owner_id,id,scope_kind,scope_id,configuration_hash,
            source_refs_json,host_state_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)''',
            ('owner','stale','conversation','chat','frozen','[]','{"private":"old reply"}',STAMP,STAMP))
    with pytest.raises(ProductionLearningDatabaseError,match='private content'):
        validate_initial_import_pair(stage)
    with closing(sqlite3.connect(stage / 'learning.sqlite3')) as db, db:
        db.execute("DELETE FROM learning_harness_run WHERE id='stale'")
    with closing(sqlite3.connect(stage / 'nautilus.sqlite3')) as db, db:
        db.execute("UPDATE message SET content='Must not be resurrected'")
    with pytest.raises(InitialImportStageError, match='purged_content_present'):
        validate_initial_import_pair(stage)


def test_legacy_task_timer_is_not_silently_resumed_or_completed_on_another_device(tmp_path):
    from app.plans import PlanService
    from app.schemas import ManualPlanRequest
    with source_pair(tmp_path) as (main, learning):
        plans = PlanService(main)
        data = ManualPlanRequest(goal_title='Synthetic goal', description='', start_date='2026-10-31', end_date='2026-10-31',
            subject_title='Synthetic subject', topic_title='Synthetic topic', task_title='Synthetic task',
            task_type='review', schedule_mode='flexible', task_start_date='2026-10-31', task_due_date='2026-10-31',
            estimate_minutes=10, timer_mode='count_up', work_minutes=10, break_minutes=0)
        plan = plans.create_manual_plan('owner', data.model_dump(mode='json'))
        task = plan['subjects'][0]['topics'][0]['tasks'][0]['id']
        plans.timer_action('owner', task, 'start')
        source = tmp_path / 'snapshot'
        create_initial_import_snapshot(main.database_path, learning.database_path, source)
        with pytest.raises(InitialImportStageError, match='legacy_timer_active'):
            prepare_initial_import(source, tmp_path / 'stage', device_id='new-android-device')
        assert main.fetchone('SELECT status,ended_at FROM study_session')[:] == ('running', None)
        assert not (tmp_path / 'stage').exists()


def test_import_does_not_resume_source_countdown(tmp_path):
    with source_pair(tmp_path, learning_version=57) as (main, learning):
        with learning.transaction() as c:
            c.execute("INSERT INTO study_clock_period VALUES ('countdown','owner','running',?,NULL,'')", (STAMP,))
            c.execute("INSERT INTO study_clock_interval VALUES ('interval','countdown',?,NULL)", (STAMP,))
            c.execute("INSERT INTO study_countdown VALUES ('countdown',300,NULL)")
        source=tmp_path/'snapshot'
        create_initial_import_snapshot(main.database_path,learning.database_path,source)
    stage=tmp_path/'stage'
    prepare_initial_import(source,stage,device_id='new-android-device')
    with closing(sqlite3.connect(stage/'learning.sqlite3')) as db:
        assert db.execute('SELECT count(*) FROM study_countdown').fetchone()[0]==0
        assert db.execute('SELECT status,execution_device_id FROM study_clock_period').fetchone()==('running','old-device')
