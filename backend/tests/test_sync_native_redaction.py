"""A second real purge replaces the actual native member, not lost history."""
from app.core.commands import PurgeArtifact
from test_ai_conversations import authorize, configure_provider, make_client, streaming_handler
from test_learning_verifications import verification_service
from test_sync_baseline_capture import attach, history, approved
from test_sync_receive import peer
from test_sync_capture import completed_source


def transfer(source,target):
    groups=list(dict.fromkeys(row[0] for store in source.stores.values() for row in
        store.db.fetchall('SELECT group_id FROM sync_journal WHERE actor_id=? ORDER BY seq',(source.actor,))))
    for group in groups:
        manifest,changes,blobs=source.receiver.export_group(target.actor,group)
        target.receiver.receive_manifest(source.actor,manifest)
        for proof in source.receiver._proofs(manifest,{'workspace-owner'}):target.receiver.receive_redaction(source.actor,proof)
        for change in changes:target.receiver.receive_change(source.actor,change)
        for sha,raw in blobs.items():target.receiver.receive_blob(source.actor,group,sha,raw)
        target.receiver.apply(group)


def test_native_partial_verification_then_whole_purge_keeps_completion_on_first_receiver(tmp_path):
    with make_client(tmp_path/'source', streaming_handler) as source:
        authorize(source); configure_provider(source)
        saved = history(source)
        db = source.app.state.learning.database
        artifact = db.fetchone('SELECT artifact_id FROM learning_verification_submission WHERE verification_id=?', (saved['verification'],))[0]
        version = db.fetchone("SELECT max(aggregate_version) FROM learning_event WHERE aggregate_type='action' AND aggregate_id=?", (saved['created']['action'],))[0]
        saved['created']['core'].execute(saved['created']['principal'], PurgeArtifact(
            artifact_id=artifact, expected_version=version, confirmation='PURGE'), 'old-selective-erasure')
        expected = db.fetchone('SELECT status,created_at,submitted_at FROM learning_verification WHERE id=?', (saved['verification'],))[:]
        authorization = approved(source.app.state.materials, saved['identity']['id'], 'A')
        assert not authorization['legacy_purge_blocked'], authorization['legacy_purge_blocked']
        with attach(source, 'A', authorization=authorization) as runtime:
            initial = [item for item in runtime.export_range('learning',1,99999) if item['revision']['kind']=='verification'][-1]
            assert initial['revision']['schema_version']==5
            before = runtime.read_archive(initial['revision_id'])
            assert before['source_body']['state']['challenge']
            service = verification_service(db, [])
            preview = runtime.purges.preview_domain(saved['identity'], 'verification', saved['verification'])
            runtime.purges.purge_domain(saved['identity'], 'verification', saved['verification'],
                lambda: service.purge(saved['identity'], saved['verification']), confirmed_digest=preview['digest'])
            from app.sync_history_store import archive_lookup
            revision, body, *_ = archive_lookup(runtime, initial['revision_id'])
            assert revision['schema_version']==3 and body['native_history'] is True
            assert body['replaces']['revision_id']==initial['revision_id'] and body['replaces']['schema_version']==5
            assert body['source_body']['state']['challenge'] is None
            assert [body['source_body']['state'][key] for key in ('status','created_at','submitted_at')]==list(expected)
            with peer(tmp_path/'target','B') as (_,receiver,_,__):
                for fence in runtime.purges.all_fences(): receiver.purges.accept(fence)
                transfer(runtime, receiver)
                target = receiver.databases['learning']
                assert target.fetchone('SELECT status,created_at,submitted_at FROM learning_verification WHERE id=?', (saved['verification'],))[:]==expected
                assert target.fetchone('SELECT status FROM learning_action WHERE id=?', (saved['created']['action'],))[0]=='completed'
                assert target.fetchone('SELECT status FROM learning_session WHERE id=?', (saved['session'],))[0]=='ended'
                assert target.fetchone('PRAGMA foreign_key_check') is None


def test_old_material_and_answer_first_baseline_keeps_tombstones_and_library_relationship(tmp_path):
    with make_client(tmp_path/'source', streaming_handler) as source:
        authorize(source); configure_provider(source)
        identity = source.app.state.auth.ensure_local_identity()
        chat, material, run = completed_source(source, identity)
        materials = source.app.state.materials
        materials.store_in_library(identity, 'conversation', chat, material['material_id'])
        materials.purge(identity, material['material_id'])
        expected = source.app.state.database.fetchone('SELECT status,finished_at,updated_at FROM ai_run WHERE id=?',(run['id'],))[:]
        library = materials.db.fetchone('SELECT created_at,removed_at FROM learning_material_library WHERE material_id=?',(material['material_id'],))[:]
        authorization = approved(materials, identity['id'], 'A')
        assert not authorization['legacy_purge_blocked'], authorization['legacy_purge_blocked']
        with attach(source,'A',authorization=authorization) as runtime, peer(tmp_path/'target','B') as (_,receiver,_,__):
            for fence in runtime.purges.all_fences(): receiver.purges.accept(fence)
            transfer(runtime, receiver)
            assert receiver.databases['main'].fetchone('SELECT status,finished_at,updated_at FROM ai_run WHERE id=?',(run['id'],))[:]==expected
            assert receiver.databases['learning'].fetchone('SELECT title,content,url FROM learning_task_material WHERE id=?',(material['id'],))[:]==(None,None,None)
            assert receiver.databases['learning'].fetchone('SELECT created_at,removed_at FROM learning_material_library WHERE material_id=?',(material['material_id'],))[:]==library
            assert receiver.databases['learning'].fetchone('PRAGMA foreign_key_check') is None


def test_native_evidence_host_continues_on_peer_and_clears_remaining_source(tmp_path):
    import asyncio
    from app.core.commands import StartSession, SaveTextArtifact, EndSession
    from app.standards import load_approved_standard_package, seed_standard_package
    from test_sync_learning_stream import chain
    with make_client(tmp_path/'source', streaming_handler) as source:
        authorize(source)
        identity=source.app.state.auth.ensure_local_identity(); db=source.app.state.learning.database
        source.app.state.learning.principal(identity)
        seed_standard_package(db,identity['id'],load_approved_standard_package())
        criterion=dict(db.fetchone('SELECT id,outcome_id,context_key FROM learning_criterion_version WHERE owner_id=?',(identity['id'],)))
        created=chain(db,identity['id'],'native-host-evidence',standard=criterion)
        core,principal=created['core'],created['principal']
        session=core.execute(principal,StartSession(delegation_id=created['delegation'],expected_version=2),'start')
        artifacts=[core.execute(principal,SaveTextArtifact(session_id=session['id'],expected_version=version,
            content='regex: ^Nautilus[0-9]+$\nsample: Nautilus42'),'artifact-'+str(version)) for version in (3,4)]
        core.execute(principal,EndSession(session_id=session['id'],disposition='ended',expected_version=5),'end')
        from app.evidence import EvidenceService
        from app.evidence_events import EvidenceEventService
        from app.learning_service import LearningService
        evidence=EvidenceService(LearningService(db),evidence_events=EvidenceEventService(db))
        async def analyze():
            return [await evidence.analyze(identity,item['id'],'analyze-'+item['id']) for item in artifacts]
        analyzed=asyncio.run(analyze()); claim=analyzed[1]['claims'][0]
        from app.review import ReviewService
        from app.state_derivation import StateDerivationService
        events=EvidenceEventService(db)
        reviews=ReviewService(LearningService(db),StateDerivationService(LearningService(db),events),events)
        reviews.batch_review(identity,[item['claims'][0]['id'] for item in analyzed],'adopt','OLD SHARED REASON','old-adopt')
        core.execute(principal,PurgeArtifact(artifact_id=artifacts[0]['id'],expected_version=6,confirmation='PURGE'),'old-purge')
        authorization=approved(source.app.state.materials,identity['id'],'A')
        assert not authorization['legacy_purge_blocked'],authorization['legacy_purge_blocked']
        with attach(source,'A',authorization=authorization) as a,peer(tmp_path/'target','B') as (target,b,other,__):
            for fence in a.purges.all_fences():b.purges.accept(fence)
            transfer(a,b)
            old_native={envelope['event']['id'] for change in a.export_range('learning',1,99999)
                if change['revision']['kind']=='learning_evidence_stream' and change['revision']['schema_version']==5
                for envelope in a.read_archive(change['revision_id'])['source_body']['events'] if envelope.get('original_metadata_missing')}
            target.app.state.review.review(other,claim['id'],'question','POST BASELINE REVIEW','peer-review')
            changes=[item for item in b.export_range('learning',1,99999) if item['revision']['kind']=='learning_evidence_stream' and item['revision']['schema_version']==5]
            assert any(b.read_archive(item['revision_id']).get('basis_revision_ids') for item in changes)
            transfer(b,a)
            assert a.databases['learning'].fetchone('SELECT status FROM learning_evidence_claim WHERE id=?',(claim['id'],))[0]=='questioned'
            for event_id in old_native:
                assert b.databases['learning'].fetchone('SELECT 1 FROM sync_event_origin WHERE event_id=?',(event_id,)) is None
            preview=b.purges.preview_domain(other,'artifact',artifacts[1]['id'])
            version=b.databases['learning'].fetchone('SELECT version FROM learning_action WHERE id=?',(created['action'],))[0]
            from app.learning_domain import Principal
            b.purges.purge_domain(other,'artifact',artifacts[1]['id'],lambda:target.app.state.learning.core.execute(
                Principal.user(other['id']),PurgeArtifact(artifact_id=artifacts[1]['id'],expected_version=version,confirmation='PURGE'),'new-purge'),confirmed_digest=preview['digest'])
            for fence in b.purges.all_fences():a.purges.accept(fence)
            transfer(b,a)
            for runtime in (a,b):
                assert runtime.databases['learning'].fetchone('SELECT status FROM learning_evidence_claim WHERE id=?',(claim['id'],))[0]=='invalidated'
                assert runtime.databases['learning'].fetchone('PRAGMA foreign_key_check') is None
                assert all(b'POST BASELINE REVIEW' not in runtime.stores['learning'].cipher.open(row[0]) for row in runtime.databases['learning'].fetchall('SELECT content_cipher FROM sync_payload'))
