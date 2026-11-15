"""Use the stored domain result after a crash between SQLite commit and IPC reply."""
import json
from types import SimpleNamespace

import pytest

from app.artifact_creation import ArtifactCreation
from app.artifact_revision import ArtifactRevision,candidate_code
from app.harness_journal import HarnessJournalError,canonical
from app.harness_model import HarnessToolError
from test_generative_ui import EXAMPLES
from test_harness_journal import journal,journal_world,start


class Checker:
    def __init__(self):
        self.calls=[]
        self.passed=True

    async def check(self, request, parent, candidate, *, progress=None):
        self.calls.append(request['checks'])
        return {'contract':request['contract'],'parent_digest':parent,'candidate_digest':candidate,
                'passed':self.passed,'steps':['render','reload_state'] if self.passed else ['render']}


@pytest.mark.asyncio
async def test_recover_exact_candidate_verdict_and_failure_without_running_browser(journal_world):
    store=journal(journal_world);start(store)
    code,parent=candidate_code((EXAMPLES/'generated-input-check.json').read_text())
    definition={'spec':json.loads(code),'code':code}
    submitted=[None]
    source=SimpleNamespace(reference={'digest':parent,'answer_id':'origin'},check=lambda:None,
        bound=lambda _: (definition,submitted[0]),resolve=lambda _:canonical({'submitted_state':submitted[0]}))
    checker=Checker();revision=ArtifactRevision(source,store,checker)
    tools={t.schema['name']:t for t in revision.tools()}
    edit={'base_digest':parent,'edits':[{'field':'jsFunctions','old_string':'moves.pop();','new_string':'moves.splice(-2,2);'}]}
    assert tools['artifact_edit'].recover_result(edit,'first') is None
    edited=await revision.edit(edit)
    assert tools['artifact_edit'].recover_result(edit,'first')==(edited,False)
    version=json.loads(edited)['candidate_digest']
    proposal={'parent_digest':parent,'code':revision.result('artifact_candidate','candidate:'+version)['code']}
    assert tools['artifact_propose'].recover_result(proposal,'proposal')==(edited,False)
    args={'candidate_digest':version,'checks':[{'op':'visible','selector':'#undo'}]}
    verdict=tools['artifact_verify']
    assert verdict.recover_result(args,'before') is None
    expected=await revision.verify(args,'real')
    assert verdict.recover_result(args,'real')==(expected,False)
    assert await revision.verify(args,'again')==expected
    assert len(checker.calls)==1
    other={**args,'checks':[{'op':'visible','selector':'#missing'}]}
    with pytest.raises(HarnessJournalError,match='effect_conflict'):
        verdict.recover_result(other,'real')
    submitted[0]={'state':{'moves':[]},'controls':[]}
    with pytest.raises(HarnessJournalError,match='effect_conflict'):
        verdict.recover_result(args,'real')
    submitted[0]=None
    checker.passed=False
    with pytest.raises(HarnessToolError) as failed: await revision.verify(other,'failure')
    assert verdict.recover_result(other,'failure')==('Error: '+str(failed.value),True)
    probe={'parent_digest':parent,'checks':other['checks']}
    diagnostic=await revision.inspect(probe,'inspect')
    assert tools['artifact_inspect'].recover_result(probe,'inspect')==(diagnostic,False)
    assert len(checker.calls)==3


@pytest.mark.asyncio
@pytest.mark.parametrize('raw_smoke',[False,True])
async def test_new_work_resume_between_check_and_selection_reuses_saved_verdict(journal_world,raw_smoke):
    store=journal(journal_world); start(store); checker=Checker()
    creator=ArtifactCreation(store,checker,lambda:None)
    code=(EXAMPLES/'generated-board.json').read_text().strip()
    plan=[] if raw_smoke else [{'op':'visible','selector':'#board'}]
    args={'code':code} if raw_smoke else {'spec':json.loads(code),'checks':plan}
    original=store.apply_transactional
    def stop(key,name,info,apply):
        value=original(key,name,info,apply)
        if name=='artifact_new_verdict':raise InterruptedError('test: receipt committed')
        return value
    store.apply_transactional=stop
    with pytest.raises(InterruptedError):await creator.create(args,'cut')
    store.apply_transactional=original
    text,is_error=creator.recover_result(args,'cut')
    assert is_error and not creator.records('artifact_standalone')
    version=json.loads(text.removeprefix('Error: '))['candidate_digest']
    # A second crash even closer to selection can leave only its write intent.
    info={'digest':version,'contract':'interaction/1','verification':'render_reload' if raw_smoke else 'actions'}
    store.prepare_effect('standalone','artifact_standalone',info)
    assert 'selected' not in creator.continuation_state()
    assert creator.recover_result(args,'cut')==(text,is_error)
    retry={'base_digest':version,'checks':plan}
    selected=await creator.create(retry,'continued')
    assert creator.recover_result(args,'cut')==(selected,False)
    assert len(checker.calls)==1 and len(creator.records('artifact_standalone'))==1
    assert json.loads(selected)['verification']==('render_reload' if raw_smoke else 'actions')


@pytest.mark.asyncio
async def test_finished_replay_is_read_only_and_does_not_reopen_retired_work(journal_world):
    from app.harness_process import run_harness
    from test_harness_bridge import NODE,SCRIPT,make_session,require_core,response
    require_core()
    store=journal(journal_world);requests=[]
    def answer(request):
        requests.append(request)
        return response('openai_compatible',call=False)
    first=make_session('openai_compatible',answer);first.journal=store
    first.begin_journal(scope_kind='conversation',scope_id='fixture')
    assert (await run_harness(first,executable=NODE,script=SCRIPT))['status']=='succeeded'
    assert len(requests)==1
    finished=store.inspect()
    for retired in [False,True]:
        next_model=make_session('openai_compatible',answer);next_model.journal=store
        try:
            with pytest.raises(HarnessJournalError,match='explicit_continue_required'):
                next_model.resume_journal(read_completed=True)
            with pytest.raises(HarnessJournalError,match='not_resumable'):
                next_model.resume_journal(continue_authorized=True)
            if retired:
                store.retire_content()
                with pytest.raises(HarnessJournalError,match='not_resumable'):
                    next_model.resume_journal(continue_authorized=True,read_completed=True)
            else:
                assert next_model.resume_journal(continue_authorized=True,read_completed=True) is True
                assert next_model.completed and next_model.blocks==first.blocks
                assert store.inspect()['epoch']==finished['epoch']
            assert len(requests)==1
        finally:
            next_model.close()


@pytest.mark.asyncio
async def test_google_repeated_local_ids_have_distinct_step_receipts_and_preserve_wire_ids(journal_world):
    import httpx
    from app.harness_model import HarnessModelSession,HarnessTool
    from app.harness_process import run_harness
    from app.providers import ProviderConfig,build_provider
    from test_harness_bridge import CONTEXT,NODE,SCRIPT,require_core,sse
    require_core()
    store=journal(journal_world);requests=[];receipt_keys=[]
    def respond(request):
        body=json.loads(request.content);requests.append(body);step=len(requests)
        if step<=3:
            native={'name':'check_work','args':{'step':str(step)}}
            if step==3:native['id']='google-local-0'  # A genuine provider ID, not a locally inserted one.
            parts=[{'functionCall':native,'thoughtSignature':f'signed-{step}'}]
        else:
            parts=[{'text':'finished'}]
        return sse([('',{'candidates':[{'content':{'role':'model','parts':parts},'finishReason':'STOP'}]})])
    async def execute(args,receipt):
        receipt_keys.append(receipt)
        return store.apply_transactional('verify:'+receipt,'fixture',args,lambda *_:args['step'])
    async def unavailable(args):raise AssertionError('scoped call required')
    schema={'name':'check_work','description':'check','parameters':{'type':'object','properties':{'step':{'type':'string'}},
                                                                     'required':['step']}}
    provider=build_provider(ProviderConfig('https://fixture.test/v1','fixture','fixture-secret',provider_kind='google'),
                            transport=httpx.MockTransport(respond))
    model=HarnessModelSession(provider,CONTEXT,[HarnessTool(schema,lambda _:None,unavailable,
        execute_scoped=execute,step_receipt=True)],check=lambda:None,max_model_steps=5,journal=store,scoped_receipts=True)
    model.begin_journal(scope_kind='conversation',scope_id='fixture')
    result=await run_harness(model,executable=NODE,script=SCRIPT)
    assert result['status']=='succeeded',result
    assert receipt_keys==['s1-c1','s2-c1','s3-c1']
    wire=[part['functionResponse'] for message in requests[-1]['contents'] for part in message['parts'] if 'functionResponse' in part]
    assert [x.get('id') for x in wire]==[None,None,'google-local-0']
    assert [x['response']['result'] for x in wire]==['1','2','3']


def test_explicit_recovery_cannot_fall_through_to_a_new_unbound_run():
    from app.harness_stream import HarnessRuntime
    from test_harness_bridge import CONTEXT,NODE,SCRIPT
    runtime=HarnessRuntime(NODE,SCRIPT)
    with pytest.raises(HarnessJournalError,match='not_resumable'):
        runtime.stream(None,CONTEXT,check=lambda:None,continue_authorized=True)


@pytest.mark.asyncio
async def test_numbered_checks_select_only_their_saved_revision_and_survive_reopen(journal_world):
    store = journal(journal_world)
    start(store)
    code, parent = candidate_code((EXAMPLES/'generated-input-check.json').read_text())
    definition = {'spec': json.loads(code), 'code': code}
    submitted = [None]
    source = SimpleNamespace(reference={'digest':parent,'answer_id':'origin'}, check=lambda: None,
        bound=lambda _: (definition, submitted[0]),
        resolve=lambda _: canonical({'answer_id':'origin','submitted_state':submitted[0]}))
    checker = Checker()
    revision = ArtifactRevision(source, store, checker, numbered_checks=True)
    checks = [{'op':'visible','selector':'#undo'}]
    args = []
    for suffix in ('first','second'):
        digest = json.loads(revision.store_candidate(json.dumps({**definition['spec'], 'css': '/* '+suffix+' */'})))['candidate_digest']
        args.append({'candidate_digest':digest,'checks':checks})

    checker.passed = False
    with pytest.raises(HarnessToolError):
        await revision.verify(args[0], 'failed-check')
    checker.passed = True
    first = await revision.verify(args[0], 's3-c1')
    second = await revision.verify(args[1], 's4-c1')
    assert [json.loads(v)['choice'] for v in (first,second)] == [2,3]
    reopened = ArtifactRevision(source, store, checker, numbered_checks=True)
    assert reopened.recover_check(args[0], 's3-c1', original=False) == (first,False)
    assert await reopened.verify(args[0], 's5-c1') == first
    assert len(checker.calls) == 3
    assert [check['choice'] for check in reopened.continuation_state()['verified']] == [2,3]
    for value in (1, True, '2', 4):
        with pytest.raises(HarnessToolError):
            reopened.validate_commit({'choice':value})
    select = {'choice':2}
    reopened.validate_commit(select)
    assert reopened.selection(select) == {'candidate_digest':args[0]['candidate_digest'],'receipt':'verify:s3-c1'}
    submitted[0] = {'state':{'moves':[]}}
    with pytest.raises(HarnessToolError, match='当前作品'):
        reopened.validate_commit(select)
    legacy = ArtifactRevision(source, store, checker)
    assert legacy.tools()[-1].schema['parameters']['required'] == ['candidate_digest','receipt']
    assert reopened.tools()[-1].schema['parameters']['required'] == ['choice']

@pytest.mark.asyncio
async def test_offered_tools_follow_receipts_across_calls_and_reopen(journal_world):
    from app.artifact_tool_policy import ArtifactToolPolicy

    store = journal(journal_world)
    start(store)
    parent_code, parent = candidate_code((EXAMPLES / 'generated-input-check.json').read_text())
    new_code = (EXAMPLES / 'generated-board.json').read_text().strip()
    source = SimpleNamespace(reference={'digest': parent}, resolve=lambda _: None, check=lambda: None,
                             bound=lambda _: ({'spec': json.loads(parent_code)}, None))
    checker = Checker()
    creator = ArtifactCreation(store, checker, lambda: None)
    revision = ArtifactRevision(source, store, checker, creator=creator)
    policy = ArtifactToolPolicy(store, revision.tools())
    initial = {schema['name'] for schema in policy.available()}
    assert 'artifact_create' in initial and 'artifact_verify' not in initial

    # One call in the offered batch starts a revision. The same batch neither
    # gains verify nor keeps the now-conflicting independent creation capability.
    candidate = json.loads(await revision.propose({'parent_digest': parent, 'code': new_code}))
    for name in ('artifact_create', 'artifact_verify'):
        with pytest.raises(HarnessToolError, match='当前作品状态'):
            policy.check_dispatch(name)
    verified = {'candidate_digest': candidate['candidate_digest'], 'checks': [{'op': 'visible', 'selector': '#board'}]}
    assert 'artifact_verify' in {schema['name'] for schema in policy.available()}
    policy.check_dispatch('artifact_verify')
    verdict = await revision.verify(verified, 'check-1')
    reopened = ArtifactToolPolicy(store, revision.tools())
    offered = {schema['name'] for schema in reopened.available()}
    assert 'artifact_commit' in offered and 'artifact_create' not in offered
    # Pending-call recovery consults the durable receipt even without a new tool dispatch.
    assert revision.recover_check(verified, 'check-1', original=False) == (verdict, False)
    assert len(checker.calls) == 1


@pytest.mark.asyncio
async def test_inline_recovery_after_candidate_write(journal_world, monkeypatch):
    store = journal(journal_world)
    start(store)
    code, parent = candidate_code((EXAMPLES/'generated-input-check.json').read_text())
    definition = {'spec': json.loads(code), 'code': code}
    source = SimpleNamespace(reference={'digest': parent}, check=lambda: None,
        bound=lambda _: (definition, None), resolve=lambda _: canonical({'submitted_state': None}))
    checker = Checker()
    def reopen():
        return ArtifactRevision(source, store, checker, numbered_checks=True, inline_checks=True, guide_candidate=True)
    revision = reopen()
    args = {'base_digest': parent, 'edits': [{'field': 'jsFunctions', 'old_string': 'moves.pop();',
            'new_string': 'moves.splice(-2,2);'}], 'checks': [{'op': 'visible', 'selector': '#undo'}]}
    def cut(*_):
        raise InterruptedError('candidate saved before check')
    monkeypatch.setattr(revision, 'finish_candidate', cut)
    with pytest.raises(InterruptedError):
        await revision.edit(args, 's2-c1')
    resumed = reopen()
    result, error = resumed.recover_edit(args, 's2-c1')
    assert not error and not checker.calls
    candidate = json.loads(result)
    assert 'choice' not in candidate and not resumed.pending_delivery()['verified']
    check_args = {'candidate_digest': candidate['candidate_digest'], 'checks': args['checks']}
    receipt = await resumed.verify(check_args, 's3-c1')
    assert json.loads(receipt)['choice'] == 1
    # If the host stopped after the check write and before the call reply, recovery
    # can retrieve the exact verdict (including a reused receipt) without execution.
    assert reopen().recover_check(check_args, 's3-c1', original=False) == (receipt, False)
    assert reopen().recover_edit(args, 's2-c1') == (receipt, False)
    assert len(checker.calls) == len(resumed.records('artifact_candidate')) == 1


@pytest.mark.asyncio
async def test_new_work_text_fallback_keeps_failed_check_without_publishing(journal_world):
    from app.artifact_revision import fence
    from app.providers import ProviderError
    store = journal(journal_world)
    start(store)
    checker = Checker()
    checker.passed = False
    creator = ArtifactCreation(store, checker, lambda: None)
    code = (EXAMPLES / 'generated-board.json').read_text().strip()
    with pytest.raises(HarnessToolError):
        await creator.create({'code': code}, 'new-board')
    assert await creator.publication('下面改用文字走棋。', final_text='下面改用文字走棋。') is None
    for text, final in [('准备棋盘。', ''), (fence(code), fence(code))]:
        with pytest.raises(ProviderError) as error:
            await creator.publication(text, final_text=final)
        assert error.value.kind == 'artifact_unverified'
    assert not creator.selected() and len(checker.calls) == 1


def test_completed_output_reference_survives_reopening_the_run(journal_world):
    store = journal(journal_world)
    start(store)
    code, parent = candidate_code((EXAMPLES/'generated-input-check.json').read_text())
    source = SimpleNamespace(reference={'digest': parent})
    revision = ArtifactRevision(source, store, Checker(), recover_output=True)
    correction = revision.stop_correction('作品\n```open-generative-ui\n' + code + '\n```', 'step-one')
    store.close()

    restored = journal(journal_world)
    restored.open(restored.run_id, 'write')
    revision = ArtifactRevision(source, restored, Checker(), recover_output=True)
    assert revision.continuation_state()['remaining'] == correction.notice
    creator = ArtifactCreation(restored, Checker(), lambda: None)
    args = {'code': 'output:step-one', 'checks': [{'op': 'visible', 'selector': '#board'}]}
    assert creator.candidate(args) == (code, parent)
