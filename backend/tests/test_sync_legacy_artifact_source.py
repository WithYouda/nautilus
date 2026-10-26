"""Old writer compatibility: fixed archives, never rewritten private history."""
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace

import pytest

from app.core import outcome_graph as graph_core
from app.core.commands import CorrectArtifact, CreateOutcome, SaveTextArtifact, StartSession
from app.core.graph_commands import CreateRelation
from app.sync_canonical import parse
from app.sync_legacy_artifact_source import resolve
from app.sync_storage import SyncStorageError
from test_sync_capture import records
from test_sync_core_branches import send_new
from test_sync_learning_stream import chain
from test_sync_receive import deliver, peer


@contextmanager
def old_graph_writer(monkeypatch):
    # Compatibility fixture for the writer before fact pin normalization. This
    # only changes the command's initial normalization, before canonical text,
    # hashes, events and real Sync revisions are created. No history is edited.
    current = graph_core.validate_relation

    def legacy(c, owner, fields, exclude=None, *, check_sources=True):
        return current(c, owner, fields, exclude, check_sources=False)

    with monkeypatch.context() as patch:
        patch.setattr(graph_core, 'validate_relation', legacy)
        yield


def test_legacy_graph_reads_only_its_original_fixed_artifact_branch(tmp_path, monkeypatch):
    with ExitStack() as stack:
        a, ar, ai, _ = stack.enter_context(peer(tmp_path / 'a', 'A'))
        b, br, bi, _ = stack.enter_context(peer(tmp_path / 'b', 'B'))
        setup = chain(ar.databases['learning'], ai['id'], 'legacy-source')
        ac, ap = setup['core'], setup['principal']
        session = ac.execute(ap, StartSession(delegation_id=setup['delegation'], expected_version=2), 'session')
        artifact = ac.execute(ap, SaveTextArtifact(session_id=session['id'], content='共同原文', expected_version=3), 'original')['id']
        seen_a = set()
        send_new(ar, br, seen_a)
        bc, bp = b.app.state.learning.core, b.app.state.learning.principal(bi)
        ac.execute(ap, CorrectArtifact(artifact_id=artifact, content='A2 原始依据', expected_version=4), 'a2')
        aid = records(ar, 'learning', 'learning_stream')[-1]['revision_id']
        a_fact = ar.databases['learning'].fetchone("SELECT event_id FROM learning_event WHERE event_type='artifact.corrected'")[0]
        other = ac.execute(ap, CreateOutcome(object_description='另一成果', behavior='比较', context_key='synthetic-context'), 'other')['id']
        fields = dict(source_outcome_id=setup['outcome'], target_outcome_id=other,
                      relation_type='overlap', context_key='synthetic-context', rationale='旧图谱引用 A2',
                      source_refs=[dict(kind='artifact', id=artifact, version=2)])
        with old_graph_writer(monkeypatch):
            relation = ac.execute(ap, CreateRelation(**fields), 'legacy-relation')
        graph_record = records(ar, 'learning', 'learning_stream')[-1]
        assert any(ref['revision_id'] == aid and ref['role'] == 'content' for ref in graph_record['revision']['refs'])
        adb = ar.databases['learning']
        original = dict(adb.fetchone('SELECT * FROM learning_graph_private WHERE object_id=?', (relation['id'],)))
        source = parse(original['content_json'].encode())['source_refs'][0]
        assert 'fact_event_id' not in source

        bc.execute(bp, CorrectArtifact(artifact_id=artifact, content='B2 独立原文', expected_version=4), 'b2')
        bid = records(br, 'learning', 'learning_stream')[-1]['revision_id']
        b_group = records(br, 'learning', 'learning_stream')[-1]['group_id']
        deliver(ar, br.receiver.export_group('A', b_group))
        send_new(ar, br, seen_a)
        for client, runtime, identity in ((a, ar, ai), (b, br, bi)):
            db = runtime.databases['learning']
            private = dict(db.fetchone('SELECT * FROM learning_graph_private WHERE object_id=?', (relation['id'],)))
            assert len(db.fetchall('SELECT 1 FROM learning_raw_artifact WHERE artifact_id=? AND content_version=2', (artifact,))) == 2
            with db.transaction() as c:
                assert resolve(runtime, c, identity['id'], 'learning_graph_private', private, source) == a_fact
                missing = SimpleNamespace(owner_mapping=runtime.owner_mapping, workspace=runtime.workspace, stores={})
                assert resolve(missing, c, identity['id'], 'learning_graph_private', private, source) is None
                with pytest.raises(SyncStorageError, match='private_row'):
                    resolve(runtime, c, identity['id'], 'learning_graph_private', private | dict(content_hash='0' * 64), source)
            shown = client.app.state.outcome_graph.relation(identity, relation['id'])
            assert shown['rationale'] == '旧图谱引用 A2'
            assert shown['source_refs'][0]['available'] is True
            assert 'fact_event_id' not in shown['source_refs'][0]
            assert (private['content_json'], private['content_hash']) == (original['content_json'], original['content_hash'])

        # A valid original archive can itself contain two fixed branch pins.
        # Model that older capture contract at creation time; _record still
        # creates the actual revision, payload hash and event index normally.
        from app import sync_domain_links
        actual_pins, actual_record = sync_domain_links.artifact_pins, ar._record

        def old_pins(kind, body, **options):
            if kind == 'learning_stream' and body.get('aggregate_type') == 'outcome_relation':
                return {}
            return actual_pins(kind, body, **options)

        def both_refs(partition, c, group, owner, kind, object_id, body, **options):
            if kind == 'learning_stream' and body.get('aggregate_type') == 'outcome_relation':
                target = next(ref for ref in options['refs'] if ref['revision_id'] == aid)
                options['refs'] = [*options['refs'], target | dict(revision_id=bid)]
            return actual_record(partition, c, group, owner, kind, object_id, body, **options)

        with old_graph_writer(monkeypatch), monkeypatch.context() as patch:
            patch.setattr(sync_domain_links, 'artifact_pins', old_pins)
            patch.setattr(ar, '_record', both_refs)
            ambiguous = ac.execute(ap, CreateRelation(**(fields | dict(context_key='another-context'))), 'ambiguous-legacy-relation')
        private = dict(adb.fetchone('SELECT * FROM learning_graph_private WHERE object_id=?', (ambiguous['id'],)))
        with adb.transaction() as c:
            assert resolve(ar, c, ai['id'], 'learning_graph_private', private, source) is None
        assert a.app.state.outcome_graph.relation(ai, ambiguous['id'])['source_refs'][0]['available'] is False

        # Erasing the exact historical A2 row must not drift to surviving B2.
        # This transaction is the retained-row result of a source erasure; it
        # does not change the graph's immutable body, hash, event or archive.
        with ar.internal(), adb.transaction() as c:
            c.execute('UPDATE learning_raw_artifact SET content=NULL,content_hash=NULL,purged_at=? WHERE owner_id=? AND artifact_id=? AND content_version=2 AND fact_event_id=?',
                      ('2026-10-27T08:00:00Z', ai['id'], artifact, a_fact))
        private = dict(adb.fetchone('SELECT * FROM learning_graph_private WHERE object_id=?', (relation['id'],)))
        with adb.transaction() as c:
            assert resolve(ar, c, ai['id'], 'learning_graph_private', private, source) is None
        shown = a.app.state.outcome_graph.relation(ai, relation['id'])
        assert shown['source_refs'][0]['available'] is False
        assert shown['rationale'] is None
        assert (private['content_json'], private['content_hash']) == (original['content_json'], original['content_hash'])
