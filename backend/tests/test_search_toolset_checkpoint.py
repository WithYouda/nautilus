"""Tool resume keeps consumed attempts and fingerprints without private bodies."""
import copy
import hashlib
import json

import pytest

from app.outbound import OutboundApprovals, RunOutbound
from app.search_adapters import SearchError
from app.search_runtime import SearchToolset
from test_search_toolset import LocalKnowledge, PRIVATE, WebService, call, invoke, run


POLICY_TIME = '2026-11-07T00:00:00+00:00'
QUERY = 'SYNTHETIC-PRIVATE-SEARCH-QUERY'
LOCAL_QUERY = 'SYNTHETIC-PRIVATE-LOCAL-QUERY'


def trace_for(search_run):
    return {**search_run.initial_trace(), 'requests': []}


def boundary():
    return RunOutbound(OutboundApprovals(), owner='owner', kind='conversation', scope_id='scope',
                       run_id='run', active=lambda: True)


def test_policy_time_is_frozen_separately_from_body_free_checkpoint(monkeypatch):
    monkeypatch.setattr('app.search_runtime.now', lambda: POLICY_TIME)
    original = SearchToolset(WebService([]), run(), [], lambda _: None)
    monkeypatch.setattr('app.search_runtime.now', lambda: '2027-01-01T00:00:00+00:00')
    restored = SearchToolset(WebService([]), run(), [], lambda _: None, policy_time=original.policy_time)
    assert original.policy_time == restored.policy_time == POLICY_TIME
    assert restored.messages == original.messages
    assert POLICY_TIME in restored.messages[0]['content']
    assert 'policy_time' not in restored.checkpoint()


def test_replayed_policy_query_does_not_recreate_a_single_use_outbound_grant():
    prior = boundary()
    prior.public_query = QUERY
    original = SearchToolset(WebService([]), run(), [], lambda _: None, outbound=prior, policy_time=POLICY_TIME)
    current = boundary()
    restored = SearchToolset(WebService([]), run(), [], lambda _: None, outbound=current,
                             policy_time=POLICY_TIME, policy_public_query=original.policy_query)
    assert restored.messages == original.messages
    assert current.public_query == '' and not current.public_calls and not current.public_urls and not current.review_cache
    assert QUERY not in json.dumps(restored.checkpoint())


@pytest.mark.asyncio
async def test_completed_failed_and_local_calls_restore_remaining_budget_and_deduplication():
    traces, snapshots = [], []

    class FailingWeb(WebService):
        async def invoke(self, search_run, params, **kwargs):
            # The persisted domain budget and dedupe entry precede actual reads.
            latest = snapshots[-1]
            assert latest['web_attempts'] == len(self.calls) + 1
            assert len(latest['seen']) == latest['web_attempts']
            if params['query'] == QUERY + '-failed':
                self.calls.append((copy.deepcopy(params), False))
                raise SearchError('Synthetic service unavailable')
            return await super().invoke(search_run, params, **kwargs)

    web, knowledge = FailingWeb([]), LocalKnowledge()
    knowledge.budget = 3
    search_run = run(4, {'topic': 'finance'})
    toolset = SearchToolset(web, search_run, [], traces.append, knowledge=knowledge, policy_time=POLICY_TIME)
    toolset.on_change = lambda: snapshots.append(toolset.checkpoint())
    await invoke(toolset, call(params={'query': '  ' + QUERY + '  ', 'topic': 'general'}))
    failed = await invoke(toolset, call(params={'query': QUERY + '-failed'}, call_id='failed'))
    assert json.loads(failed[-1]['content'])['error'] == 'Synthetic service unavailable'
    await invoke(toolset, call('search_knowledge_base', {'query': LOCAL_QUERY}, 'local'))
    saved = toolset.checkpoint()
    assert snapshots[-1] == saved
    assert (saved['attempts'], saved['web_attempts'], saved['local_attempts']) == (3, 2, 1)
    assert saved['succeeded'] is True and (saved['web_budget'], saved['local_budget']) == (4, 3)
    serialized = json.dumps(saved, ensure_ascii=False)
    assert all(secret not in serialized for secret in (QUERY, LOCAL_QUERY, PRIVATE, 'https://'))
    normalized = json.dumps({'query': QUERY, 'topic': 'finance'}, sort_keys=True, ensure_ascii=False)
    assert ['search_web', hashlib.sha256(normalized.encode()).hexdigest()] in saved['seen']

    resumed_web, resumed_knowledge, resumed_traces = WebService([]), LocalKnowledge(), []
    resumed_knowledge.budget = 3
    resumed = SearchToolset(resumed_web, search_run, [], resumed_traces.append,
                            knowledge=resumed_knowledge, policy_time=POLICY_TIME)
    host_trace = traces[-1]
    resumed.restore_checkpoint(saved, trace=host_trace)
    assert resumed.checkpoint() == saved and not resumed_web.calls and not resumed_knowledge.used
    assert len(resumed.available_tools()) == 3
    # Model key ordering, leading spaces, and overridden filters keep their old
    # normalized identity; both failed and successful requests remain consumed.
    duplicate = await invoke(resumed, call(params={'topic': 'finance', 'query': QUERY}, call_id='again'))
    failed_again = await invoke(resumed, call(params={'query': QUERY + '-failed'}, call_id='failed-again'))
    local_again = await invoke(resumed, call('search_knowledge_base', {'query': LOCAL_QUERY}, 'local-again'))
    for events in (duplicate, failed_again, local_again):
        assert '请勿重复' in json.loads(events[-1]['content'])['error']
    assert not resumed_web.calls and not resumed_knowledge.used
    assert (resumed.attempts, resumed.checkpoint()['web_attempts'], resumed.checkpoint()['local_attempts']) == (6, 4, 2)
    assert resumed.available_tools() == resumed_knowledge.tools
    assert resumed_traces[-1]['status'] == 'succeeded'
    host_trace['items'].clear()
    resumed.finish()
    assert resumed_traces[-1]['items'], 'The authorized host projection must be copied'


@pytest.mark.parametrize('change', [
    {'version': True},
    {'attempts': -1},
    {'web_attempts': 1},
    {'seen': [['search_web', 'not-a-digest']]},
    {'seen': [('search_web', 'a' * 64)]},
    {'query': QUERY},
])
def test_invalid_checkpoint_is_atomic_and_cannot_execute_or_notify(change):
    web, outbound, traces, notifications = WebService([]), boundary(), [], []
    search_run = run(3)
    toolset = SearchToolset(web, search_run, [], traces.append, outbound=outbound)
    before = toolset.checkpoint()
    bad = {**before, **change}
    toolset.on_change = lambda: notifications.append(toolset.checkpoint())
    with pytest.raises(SearchError) as caught:
        toolset.restore_checkpoint(bad, trace=trace_for(search_run))
    assert caught.value.kind == 'checkpoint_invalid'
    assert toolset.checkpoint() == before and not outbound.denied
    assert not web.calls and not notifications and not traces and not outbound.approvals.pending


@pytest.mark.parametrize('domain', ['web', 'local'])
def test_changed_fixed_budget_refuses_restore_without_partial_state(domain):
    knowledge = LocalKnowledge()
    original = SearchToolset(WebService([]), run(3), [], lambda _: None, knowledge=knowledge)
    saved = original.checkpoint()
    changed_knowledge = LocalKnowledge()
    changed_knowledge.budget = knowledge.budget - (domain == 'local')
    search_run = run(3 - (domain == 'web'))
    changed = SearchToolset(WebService([]), search_run, [], lambda _: None, knowledge=changed_knowledge)
    before = changed.checkpoint()
    with pytest.raises(SearchError) as caught:
        changed.restore_checkpoint(saved, trace=trace_for(search_run))
    assert caught.value.kind == 'configuration_changed'
    assert changed.checkpoint() == before


@pytest.mark.asyncio
async def test_saved_denial_stays_denied_and_restores_no_approval_state():
    outbound, search_run = boundary(), run(3)
    outbound.denied = True
    outbound.public_urls.add('https://private.example/approved-url')
    outbound.public_calls.add('old-approved-call')
    outbound.review_cache[('synthetic-request', 1)] = 'public'
    original = SearchToolset(WebService([]), search_run, [], lambda _: None, outbound=outbound)
    saved = original.checkpoint()
    assert saved['web_denied'] is True
    assert all(secret not in json.dumps(saved) for secret in ('approved-url', 'old-approved-call', 'synthetic-request'))
    web, current = WebService([]), boundary()
    resumed = SearchToolset(web, search_run, [], lambda _: None, outbound=current)
    resumed.restore_checkpoint(saved, trace=trace_for(search_run))
    assert current.denied and not resumed.available_tools()
    assert not current.public_urls and not current.public_calls and not current.review_cache
    assert not current.approvals.pending
    rejected = await invoke(resumed, call())
    assert '用户拒绝' in json.loads(rejected[-1]['content'])['error'] and not web.calls
    current.denied = False
    assert not resumed.available_tools() and current.denied
    # Even a checkpoint written before refusal cannot remove a current refusal.
    resumed.restore_checkpoint({**saved, 'web_denied': False}, trace=trace_for(search_run))
    assert resumed.checkpoint()['web_denied'] is True
    # There is also no fallback HTTP path if a new host omits its boundary.
    no_boundary = SearchToolset(web, search_run, [], lambda _: None)
    no_boundary.restore_checkpoint(saved, trace=trace_for(search_run))
    await invoke(no_boundary, call())
    assert not web.calls


@pytest.mark.asyncio
@pytest.mark.parametrize('domain', ['web', 'local'])
@pytest.mark.parametrize('phase', ['attempt', 'fingerprint'])
async def test_notification_failure_prevents_actual_read(domain, phase):
    web, knowledge, snapshots = WebService([]), LocalKnowledge(), []
    toolset = SearchToolset(web, run(3), [], lambda _: None, knowledge=knowledge)

    def fail_before_read():
        saved = toolset.checkpoint()
        snapshots.append(saved)
        if phase == 'attempt' or saved['seen']:
            raise RuntimeError('Synthetic persistence failed')

    toolset.on_change = fail_before_read
    tool_call = call() if domain == 'web' else call('search_knowledge_base', {'query': LOCAL_QUERY})
    with pytest.raises(RuntimeError, match='Synthetic persistence failed'):
        await invoke(toolset, tool_call)
    assert not web.calls and not knowledge.used and toolset.attempts == 1
    assert bool(snapshots[-1]['seen']) == (phase == 'fingerprint')


def test_restore_notification_failure_rolls_back_all_state_and_denial():
    web, outbound, traces = WebService([]), boundary(), []
    search_run = run(3)
    toolset = SearchToolset(web, search_run, [], traces.append, outbound=outbound)
    before = toolset.checkpoint()
    value = {**before, 'attempts': 1, 'web_attempts': 1, 'web_denied': True,
             'seen': [['search_web', 'a' * 64]]}

    def fail():
        assert toolset.attempts == 1 and outbound.denied
        raise RuntimeError('Synthetic persistence failed')

    toolset.on_change = fail
    with pytest.raises(RuntimeError, match='Synthetic persistence failed'):
        toolset.restore_checkpoint(value, trace={**trace_for(search_run), 'query': QUERY})
    assert toolset.checkpoint() == before and not outbound.denied and not web.calls
    toolset.finish()
    assert 'query' not in traces[-1]


def test_external_denial_change_notifies_before_more_tools_are_offered():
    outbound, saved = boundary(), []
    toolset = SearchToolset(WebService([]), run(3), [], lambda _: None, outbound=outbound)
    toolset.on_change = lambda: saved.append(toolset.checkpoint())
    outbound.denied = True
    assert not toolset.available_tools()
    assert len(saved) == 1 and saved[0]['web_denied'] is True


@pytest.mark.asyncio
async def test_unreturned_read_retry_keeps_spent_quota_and_survives_a_second_restart():
    web, traces = WebService([]), []
    search_run = run(3)
    original = SearchToolset(web, search_run, [], traces.append)
    await invoke(original, call(params={'query': QUERY}))
    original.allow_interrupted_read_retry('search_web', {'query': QUERY})
    saved = original.checkpoint()
    assert saved['attempts'] == saved['web_attempts'] == 1 and saved['succeeded'] and not saved['seen']
    resumed = SearchToolset(web, search_run, [], lambda _: None)
    resumed.restore_checkpoint(saved, trace=traces[-1])
    assert len(web.calls) == 1, 'Restoration itself cannot retry the unconfirmed read'
    await invoke(resumed, call(params={'query': QUERY}, call_id='explicit-retry'))
    assert len(web.calls) == 2 and resumed.checkpoint()['web_attempts'] == 2
