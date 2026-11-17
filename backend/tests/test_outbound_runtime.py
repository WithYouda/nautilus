"""A2 request approval through synthetic app runs and mocked HTTP transports."""
import json
import time

import httpx
import pytest

from app.outbound import ApprovalError
from test_ai_conversations import authorize, configure_provider, create_task, make_client, read_sse, start_conversation
from test_search_runtime import answer_chunk, chat_stream, save_tavily, search_call


SEARCH_URL = "https://api.tavily.com/search"
PRIVATE = "synthetic private material 4821"


def _handler(query=PRIVATE, **extra):
    calls = []

    def handle(request):
        payload = json.loads(request.content) if request.content else {}
        calls.append((str(request.url), payload))
        if str(request.url) == SEARCH_URL:
            return httpx.Response(200, json={"results": [{"title": "Source", "url": "https://source.example/a",
                                                       "content": "Public source"}]})
        if payload.get("stream") and payload.get("tools"):
            if any(message.get("role") == "tool" for message in payload.get("messages", [])):
                return httpx.Response(200, text=chat_stream(answer_chunk("Finished")))
            return httpx.Response(200, text=chat_stream(search_call(query, **extra)))
        if payload.get("stream"):
            return httpx.Response(200, text=chat_stream(answer_chunk("Finished")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Title"}}]})

    return handle, calls


class ScriptExecutor:
    """Exercise run-scoped consent at the custom script's HTTP boundary."""
    def __init__(self, transport):
        self.transport = transport

    async def run(self, request, before_request):
        async with httpx.AsyncClient(transport=self.transport) as client:
            call = client.build_request('POST', SEARCH_URL, json={'query': request['argument']},
                                        headers={'Authorization': 'Bearer fake-search-key'})
            await before_request(call)
            response = await client.send(call)
        return {'items': [{'title': item['title'], 'url': item['url'], 'text': item['content']}
                          for item in response.json()['results']]}


def install_test_script(search, owner, service_id):
    settings = search.get(owner)
    search.save(owner, {**settings, 'services': [{'id': service_id, 'kind': 'custom_js',
        'name': 'Script fixture', 'options': {'search_script': 'function search(){}'}}],
        'selected_service_id': service_id})
    search.script_executor = ScriptExecutor(search.transport)


def _setup(client, *, script=False):
    authorize(client)
    configure_provider(client)
    if not script:
        save_tavily(client)
    cid = start_conversation(client, create_task(client))
    if script:
        owner = client.get(f"/api/ai/conversations/{cid}").json()["conversation"]["identity_id"]
        install_test_script(client.app.state.search, owner, "tavily-test")
    return cid


def _send(client, conversation, key, *, public_query=None):
    body = {"content": "Explain with " + PRIVATE, "client_message_id": key,
            "search": {"mode": "external", "service_id": "tavily-test", "query": PRIVATE}}
    if public_query is not None:
        body["public_search_query"] = public_query
    response = client.post(f"/api/ai/conversations/{conversation}/messages", json=body)
    assert response.status_code == 202, response.text
    return response.json()


def _pending(client, conversation):
    endpoint = f"/api/outbound/requests?kind=conversation&scope_id={conversation}"
    for _ in range(100):
        response = client.get(endpoint)
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        if items:
            return items[0]
        time.sleep(.02)
    pytest.fail("approval request did not appear")


def _decide(client, item, decision, digest=None):
    return client.post(f"/api/outbound/requests/{item['id']}/decision",
                       json={"digest": digest or item["digest"], "decision": decision})


def _search_calls(calls):
    return [payload for url, payload in calls if url == SEARCH_URL]


def test_pending_survives_refresh_then_exact_approval_is_single_use(tmp_path):
    handler, calls = _handler()
    with make_client(tmp_path, handler) as client:
        conversation = _setup(client, script=True)
        sent = _send(client, conversation, "private-approve")
        item = _pending(client, conversation)
        assert PRIVATE in item["body"]
        assert item["url"] == SEARCH_URL
        assert _search_calls(calls) == []
        refreshed = client.get(f"/api/outbound/requests?kind=conversation&scope_id={conversation}").json()["items"]
        assert refreshed == [item]
        assert _decide(client, item, "approve", digest="wrong").status_code == 409
        with pytest.raises(ApprovalError):
            client.app.state.outbound.decide("another-owner", item["id"], item["digest"], "approve")
        assert _search_calls(calls) == []
        assert _decide(client, item, "approve").json() == {"status": "approve"}
        assert _decide(client, item, "approve").status_code == 409
        read_sse(client, sent["run"]["id"])
        assert len(_search_calls(calls)) == 1
        assert _search_calls(calls)[0]["query"] == PRIVATE
        replay = _send(client, conversation, "private-approve")
        assert replay["created"] is False
        assert len(_search_calls(calls)) == 1


@pytest.mark.parametrize("decision", ["deny", "cancel"])
def test_denial_or_cancellation_never_sends_private_search(tmp_path, decision):
    handler, calls = _handler()
    with make_client(tmp_path, handler) as client:
        conversation = _setup(client, script=True)
        sent = _send(client, conversation, "private-" + decision)
        item = _pending(client, conversation)
        assert _decide(client, item, decision).status_code == 200
        events = read_sse(client, sent["run"]["id"])
        assert _search_calls(calls) == []
        assert client.get(f"/api/outbound/requests?kind=conversation&scope_id={conversation}").json()["items"] == []
        if decision == "deny":
            assert events[-1][0] == "done"
            assert sum(bool(payload.get("stream")) for _, payload in calls) >= 2
        else:
            assert events[-1][0] != "done" or events[-1][1].get("run", {}).get("status") != "succeeded"


@pytest.mark.parametrize("specified", [None, "用户选定的检索词"])
def test_standard_search_sends_actual_query_without_review(tmp_path, specified):
    handler, calls = _handler("模型拟定的词")
    with make_client(tmp_path, handler) as client:
        cid = _setup(client)
        sent = _send(client, cid, 'external', public_query=specified)
        events = read_sse(client, sent['run']['id'])
        assert events[-1][0] == 'done'
        assert [p['query'] for p in _search_calls(calls)] == [specified or "模型拟定的词"]
        assert all('独立的搜索外发内容核对器' not in str(payload) for _, payload in calls)
        assert not client.app.state.outbound.pending


def test_purged_material_invalidates_pending_request(tmp_path):
    handler, calls = _handler()
    with make_client(tmp_path, handler) as client:
        conversation = _setup(client, script=True)
        material = client.post(f"/api/materials/conversation/{conversation}", json={
            "title": "Synthetic material", "content": PRIVATE})
        assert material.status_code == 201, material.text
        material = material.json()
        response = client.post(f"/api/ai/conversations/{conversation}/messages", json={
            "content": "Explain this material", "client_message_id": "purge-pending",
            "source_scope": {"mode": "reference", "version_ids": [material["id"]]},
            "search": {"mode": "external", "service_id": "tavily-test"}})
        assert response.status_code == 202, response.text
        item = _pending(client, conversation)
        assert _search_calls(calls) == []
        purged = client.post(f"/api/materials/conversation/{conversation}/{material['material_id']}/purge")
        assert purged.status_code == 200, purged.text
        assert _decide(client, item, "approve").status_code == 409
        assert _search_calls(calls) == []
