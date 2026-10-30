import asyncio
import socket

import httpx
import pytest

from app.search_script_http import MAX_FETCH_BYTES, fetch_request


def public_dns(_host, port, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))]


class TrackingTransport(httpx.MockTransport):
    closed = False

    async def aclose(self):
        self.closed = True
        await super().aclose()


@pytest.mark.asyncio
async def test_approval_precedes_dns_and_sends_frozen_request_with_pinned_host_sni():
    order = []
    sent = []
    options = {"method": "POST", "headers": {"X-Data": "approved"}, "body": "approved-body"}

    async def authorize(request):
        assert order == []
        assert str(request.url) == "https://example.com/path?private=synthetic"
        assert request.headers["Host"] == "example.com"
        assert request.content == b"approved-body"
        order.append("approve")
        await asyncio.sleep(0)
        options["method"] = "GET"
        options["headers"]["X-Data"] = "later-edit"
        options["body"] = "later-edit"
        request.headers["X-Data"] = "preview-edit"

    def resolver(host, port, **kwargs):
        assert order == ["approve"]
        assert host == "example.com"
        order.append("dns")
        return public_dns(host, port, **kwargs)

    def handler(request):
        sent.append(request)
        return httpx.Response(200, text="ok")

    result = await fetch_request("https://example.com/path?private=synthetic", options,
                                 authorize=authorize, resolver=resolver, transport=httpx.MockTransport(handler))
    assert result == {"status": 200, "ok": True, "body": "ok"}
    assert len(sent) == 1
    assert sent[0].method == "POST"
    assert str(sent[0].url) == "https://93.184.215.14/path?private=synthetic"
    assert sent[0].headers["Host"] == "example.com"
    assert sent[0].headers["X-Data"] == "approved"
    assert sent[0].content == b"approved-body"
    assert sent[0].extensions["sni_hostname"] == "example.com"


@pytest.mark.asyncio
@pytest.mark.parametrize("denial", [RuntimeError("denied"), httpx.ReadTimeout("approval timeout"), TimeoutError("approval timeout")])
async def test_denial_preserves_exception_and_prevents_dns_and_send(denial):
    async def authorize(_request):
        raise denial

    def forbidden(*_args, **_kwargs):
        pytest.fail("denied request must not reach DNS or transport")

    with pytest.raises(type(denial)) as error:
        await fetch_request("https://example.com/path", {}, authorize=authorize,
                            resolver=forbidden, transport=httpx.MockTransport(forbidden))
    assert error.value is denial


@pytest.mark.asyncio
async def test_cancel_during_approval_cannot_resume_dns_or_send():
    waiting = asyncio.Event()
    decision = asyncio.Event()

    async def authorize(_request):
        waiting.set()
        await decision.wait()

    def forbidden(*_args, **_kwargs):
        pytest.fail("cancelled approval must not reach DNS or transport")

    transport = TrackingTransport(forbidden)
    task = asyncio.create_task(fetch_request("https://example.com/path", {}, authorize=authorize,
                                            resolver=forbidden, transport=transport))
    await waiting.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    decision.set()
    await asyncio.sleep(0)
    assert transport.closed


@pytest.mark.asyncio
async def test_cancel_during_response_read_closes_stream_and_client():
    reading = asyncio.Event()

    class WaitingStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"first"
            reading.set()
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    stream = WaitingStream()
    transport = TrackingTransport(lambda _: httpx.Response(200, stream=stream))
    task = asyncio.create_task(fetch_request("https://93.184.215.14/path", {}, transport=transport))
    await reading.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stream.closed
    assert transport.closed


@pytest.mark.asyncio
async def test_mixed_public_private_dns_answers_never_send():
    def resolver(host, port, **kwargs):
        return public_dns(host, port, **kwargs) + [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

    with pytest.raises(ValueError, match="invalid_url"):
        await fetch_request("https://example.com/path", {}, resolver=resolver,
                            transport=httpx.MockTransport(lambda _: pytest.fail("private DNS answer was sent")))


@pytest.mark.asyncio
@pytest.mark.parametrize("response, expected", [
    (httpx.Response(302, headers={"Location": "http://localhost/"}), "redirect_blocked"),
    (httpx.Response(200, content=b"x" * (MAX_FETCH_BYTES + 1)), "response_too_large"),
])
async def test_redirects_and_oversized_responses_are_closed_without_followup(response, expected):
    sent = []

    def handler(request):
        sent.append(request)
        return response

    with pytest.raises(ValueError, match=expected):
        await fetch_request("https://93.184.215.14/path", {}, transport=httpx.MockTransport(handler))
    assert len(sent) == 1
    assert response.is_closed


@pytest.mark.asyncio
async def test_network_deadline_starts_after_approval():
    async def authorize(_request):
        await asyncio.sleep(.03)

    result = await fetch_request("https://93.184.215.14/path", {}, timeout=.01, authorize=authorize,
                                 transport=httpx.MockTransport(lambda _: httpx.Response(200, text="ok")))
    assert result["ok"] is True
