"""Real two-host path history advances without changing the selected route."""
from contextlib import ExitStack

from app.core.organization_commands import CreatePlan
from app.core.path_commands import ConfirmPathDecision, SavePathDraft
from app.core.learning_paths import review
from app.sync_learning_stream import stream_id
from test_sync_core_branches import send_new
from test_sync_receive import peer


def save_draft(core, principal, plan_id, label, *, expected=0, draft_id=None, draft_revision=None):
    organization = core.database.fetchone('SELECT revision FROM learning_plan_organization WHERE plan_id=?', (plan_id,))[0]
    return core.execute(principal, SavePathDraft(
        plan_id=plan_id, title=label, nodes=[dict(id=label, title=label)], edges=[],
        entry_node_id=label, current_node_id=label, reason='Reason '+label,
        expected_revision=expected, expected_organization_revision=organization,
        draft_id=draft_id, expected_draft_revision=draft_revision,
    ), 'save-'+label)


def confirm_draft(core, principal, plan_id, draft_id, key):
    preview = review(core.database.connection, principal.owner_id, plan_id, draft_id)
    return core.execute(principal, ConfirmPathDecision(plan_id=plan_id, draft_id=draft_id,
        expected_revision=preview['revision'], expected_draft_revision=preview['draft_revision'],
        review_key=preview['review_key']), key)


def selected_path(db, owner, plan_id):
    return dict(state=dict(db.fetchone('SELECT * FROM learning_plan_path_state WHERE owner_id=? AND plan_id=?', (owner, plan_id))),
                events=[tuple(row) for row in db.fetchall('''SELECT aggregate_version,event_id FROM learning_event_selection
                    WHERE owner_id=? AND aggregate_type='path' AND aggregate_id=? ORDER BY aggregate_version''', (owner, plan_id))])


def draft_record(db, draft_id):
    return {key: value for key, value in dict(db.fetchone('SELECT * FROM learning_path_draft WHERE id=?', (draft_id,))).items()
            if key != 'owner_id'}


def test_unselected_draft_revisions_and_confirmation_arrive_in_separate_batches(tmp_path):
    with ExitStack() as stack:
        a, ar, ai, _ = stack.enter_context(peer(tmp_path/'a', 'A'))
        b, br, bi, _ = stack.enter_context(peer(tmp_path/'b', 'B'))
        ac, ap = a.app.state.learning.core, a.app.state.learning.principal(ai)
        bc, bp = b.app.state.learning.core, b.app.state.learning.principal(bi)
        plan_id = ac.execute(ap, CreatePlan(title='Shared synthetic plan'), 'create-plan')['plan_id']
        seen_a = set()
        send_new(ar, br, seen_a)
        selected = save_draft(ac, ap, plan_id, 'a-selected')
        chosen = confirm_draft(ac, ap, plan_id, selected['draft_id'], 'a-confirm')
        adb, bdb = ar.databases['learning'], br.databases['learning']
        before = selected_path(adb, ai['id'], plan_id)
        selected_draft = draft_record(adb, selected['draft_id'])

        historical = save_draft(bc, bp, plan_id, 'b-first')
        draft_id = historical['draft_id']
        seen_b = set()
        send_new(br, ar, seen_b)
        assert draft_record(adb, draft_id) == draft_record(bdb, draft_id)
        assert draft_record(adb, draft_id)['status'] == 'draft'

        revised = save_draft(bc, bp, plan_id, 'b-revised', expected=1, draft_id=draft_id, draft_revision=1)
        send_new(br, ar, seen_b)
        assert draft_record(adb, draft_id) == draft_record(bdb, draft_id)
        assert draft_record(adb, draft_id)['revision'] == revised['revision'] == 2
        assert selected_path(adb, ai['id'], plan_id) == before

        confirmed = confirm_draft(bc, bp, plan_id, draft_id, 'b-confirm')
        source_events = {row['event_id']: row['event_hash'] for row in bdb.fetchall(
            "SELECT event_id,event_hash FROM learning_event WHERE aggregate_type='path' AND aggregate_id=?", (plan_id,))}
        send_new(br, ar, seen_b)
        expected = draft_record(bdb, draft_id)
        assert expected['status'] == 'confirmed'
        assert draft_record(adb, draft_id) == expected
        assert draft_record(adb, selected['draft_id']) == selected_draft
        assert selected_path(adb, ai['id'], plan_id) == before
        assert before['state']['adopted_version_id'] == chosen['version_id']
        version = adb.fetchone('SELECT * FROM learning_path_version WHERE id=?', (confirmed['version_id'],))
        assert version['private_event_id'] == bdb.fetchone('SELECT private_event_id FROM learning_path_version WHERE id=?', (confirmed['version_id'],))[0]
        assert adb.fetchone('SELECT event_id FROM learning_path_decision WHERE id=?', (confirmed['decision_id'],))[0] == bdb.fetchone(
            'SELECT event_id FROM learning_path_decision WHERE id=?', (confirmed['decision_id'],))[0]
        for event_id, source_hash in source_events.items():
            assert adb.fetchone('SELECT source_event_hash FROM sync_event_origin WHERE event_id=?', (event_id,))[0] == source_hash
        assert adb.fetchone("SELECT COUNT(*) FROM learning_event WHERE aggregate_type='path' AND aggregate_id=?", (plan_id,))[0] == 5
        ac.replay(ap)
        assert draft_record(adb, draft_id) == expected
        assert selected_path(adb, ai['id'], plan_id) == before
        assert adb.fetchone('PRAGMA foreign_key_check') is None
        assert bdb.fetchone('PRAGMA foreign_key_check') is None


def test_a_shared_draft_keeps_selected_fields_when_sibling_revises_and_confirms(tmp_path):
    with ExitStack() as stack:
        a, ar, ai, _ = stack.enter_context(peer(tmp_path/'a', 'A'))
        b, br, bi, _ = stack.enter_context(peer(tmp_path/'b', 'B'))
        ac, ap = a.app.state.learning.core, a.app.state.learning.principal(ai)
        bc, bp = b.app.state.learning.core, b.app.state.learning.principal(bi)
        plan_id = ac.execute(ap, CreatePlan(title='Shared draft plan'), 'create-plan')['plan_id']
        shared = save_draft(ac, ap, plan_id, 'shared')
        seen_a = set()
        send_new(ar, br, seen_a)
        chosen = confirm_draft(ac, ap, plan_id, shared['draft_id'], 'a-confirm-shared')
        adb = ar.databases['learning']
        before = selected_path(adb, ai['id'], plan_id)
        original = draft_record(adb, shared['draft_id'])
        assert original['status'] == 'confirmed'
        save_draft(bc, bp, plan_id, 'b-sibling', expected=1, draft_id=shared['draft_id'], draft_revision=1)
        seen_b = set()
        send_new(br, ar, seen_b)
        assert draft_record(adb, shared['draft_id']) == original
        sibling = confirm_draft(bc, bp, plan_id, shared['draft_id'], 'b-confirm-shared')
        send_new(br, ar, seen_b)
        assert draft_record(adb, shared['draft_id']) == original
        assert selected_path(adb, ai['id'], plan_id) == before
        assert before['state']['adopted_version_id'] == chosen['version_id']
        assert adb.fetchone('SELECT private_revision FROM learning_path_version WHERE id=?', (sibling['version_id'],))[0] == 2
        assert adb.fetchone('SELECT 1 FROM learning_path_decision WHERE id=?', (sibling['decision_id'],)) is not None
        assert len(ar.stores['learning'].heads('learning_stream', stream_id('path', plan_id))) == 2
        assert adb.fetchone('PRAGMA foreign_key_check') is None
