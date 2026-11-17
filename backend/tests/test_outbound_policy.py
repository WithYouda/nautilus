import asyncio

import httpx
import pytest

from app.outbound import ApprovalError, OutboundApprovals, OutboundDenied, ProviderLease, RunOutbound
from app.search_service import SearchRun
from app.search_adapters import SearchError


def run(kind='tavily', parameters=None):
    return SearchRun({'mode': 'external', 'parameters': parameters or {}}, {},
                     {'id': 'synthetic-service', 'kind': kind, 'name': 'Synthetic', 'options': {'api_key': 'fake-private-key'}})


def request(query='private', **kwargs):
    with httpx.Client() as client:
        return client.build_request('POST', 'https://api.tavily.com/search',
            headers={'Authorization': 'Bearer fake-private-key', 'Content-Type': 'application/json', 'Accept': 'application/json'},
            json={'query': query, 'max_results': 10, 'search_depth': 'advanced', 'topic': 'general',
                  'include_answer': 'advanced', 'include_images': True, **kwargs})


def context(registry, **kwargs):
    return RunOutbound(registry, owner='owner', kind='conversation', scope_id='chat', run_id='run',
                       active=lambda: True, **kwargs)


@pytest.mark.asyncio
async def test_unknown_request_bound_to_owner_digest_and_one_live_call():
    registry = OutboundApprovals()
    task = asyncio.create_task(context(registry).hook(run('custom_js'), {'query': 'private'}, fetch=False, call_id='call')(request()))
    await asyncio.sleep(0)
    pending = registry.list('owner', 'conversation', 'chat')[0]
    assert registry.list('other', 'conversation', 'chat') == []
    assert '"query":"private"' in pending['body']
    assert 'fake-private-key' not in str(pending)
    with pytest.raises(ApprovalError):
        registry.decide('other', pending['id'], pending['digest'], 'approve')
    with pytest.raises(ApprovalError):
        registry.decide('owner', pending['id'], 'changed', 'approve')
    assert not task.done()
    registry.decide('owner', pending['id'], pending['digest'], 'approve')
    with pytest.raises(ApprovalError):
        registry.decide('owner', pending['id'], pending['digest'], 'approve')
    await task
    assert not registry.pending
    other = asyncio.create_task(context(registry).hook(run('custom_js'), {'query': 'private'}, fetch=False, call_id='next')(request()))
    await asyncio.sleep(0)
    assert registry.list('owner', 'conversation', 'chat')[0]['digest'] != pending['digest']
    other.cancel()
    with pytest.raises(asyncio.CancelledError):
        await other
    assert not registry.pending


@pytest.mark.asyncio
@pytest.mark.parametrize('mutate', ['body', 'target', 'header'])
async def test_standard_adapter_only_sends_its_expected_request(mutate):
    from app.outbound_request import prepared_request
    registry = OutboundApprovals()
    service = run()
    params = {'query': 'synthetic private material'}
    guard = context(registry).hook(service, params, fetch=False, call_id='call')
    actual = await prepared_request(service, params, fetch=False)
    await guard(actual)
    if mutate == 'body':
        actual = httpx.Request('POST', actual.url, headers=actual.headers, json={**params, 'attachment': 'extra'})
    elif mutate == 'target':
        actual.url = httpx.URL('https://other.example/search')
    else:
        actual.headers['X-Private-Context'] = 'extra'
    with pytest.raises(SearchError, match='已阻止发送'):
        await guard(actual)
    assert not registry.pending


@pytest.mark.asyncio
async def test_wait_pauses_generation_deadline_and_releases_provider_slot():
    registry = OutboundApprovals()
    semaphore = asyncio.Semaphore(1)
    async def execute():
        async with ProviderLease(semaphore) as lease:
            async with asyncio.timeout(.05) as timeout:
                await context(registry, timeout=timeout, lease=lease).hook(
                    run('custom_js'), {'query': 'private'}, fetch=False, call_id='call')(request())
    task = asyncio.create_task(execute())
    await asyncio.sleep(.10)
    assert not task.done() and not semaphore.locked()
    pending = registry.list('owner', 'conversation', 'chat')[0]
    registry.decide('owner', pending['id'], pending['digest'], 'approve')
    await task
    assert semaphore._value == 1 and not registry.pending


@pytest.mark.asyncio
async def test_cancel_wait_does_not_double_release_slot_or_reuse_approval():
    registry = OutboundApprovals()
    semaphore = asyncio.Semaphore(1)
    async def execute():
        async with ProviderLease(semaphore) as lease:
            async with asyncio.timeout(.05) as timeout:
                await context(registry, timeout=timeout, lease=lease).hook(
                    run('custom_js'), {'query': 'private'}, fetch=False, call_id='call')(request())
    task = asyncio.create_task(execute())
    await asyncio.sleep(.01)
    pending = registry.list('owner', 'conversation', 'chat')[0]
    registry.decide('owner', pending['id'], pending['digest'], 'cancel')
    with pytest.raises(asyncio.CancelledError):
        await task
    assert semaphore._value == 1 and not registry.pending
