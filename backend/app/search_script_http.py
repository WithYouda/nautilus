"""Trusted HTTP bridge shared by isolated search-script runtimes."""
from __future__ import annotations

import asyncio
import inspect
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit

import httpx

MAX_FETCH_BYTES = 1024 * 1024
FORBIDDEN_HEADERS = {"host", "connection", "content-length", "transfer-encoding", "cookie", "set-cookie", "upgrade", "te", "trailer", "keep-alive"}


def _prepare_request(client, url, options):
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 for c in url):
        raise ValueError("invalid_url")
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise ValueError("invalid_url") from error
    if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("invalid_url")
    if not isinstance(options, dict):
        raise ValueError("invalid_options")
    method = str(options.get("method", "GET")).upper()
    if method not in {"GET", "POST"}:
        raise ValueError("invalid_method")
    supplied = options.get("headers", {})
    if not isinstance(supplied, dict) or len(supplied) > 32:
        raise ValueError("invalid_headers")
    headers = {}
    for key, value in supplied.items():
        if not isinstance(key, str) or not isinstance(value, str) or len(key) > 100 or len(value) > 4096:
            raise ValueError("invalid_headers")
        name = key.lower()
        if name in FORBIDDEN_HEADERS or name.startswith("proxy-") or name.startswith(":") or "\r" in key + value or "\n" in key + value:
            raise ValueError("invalid_headers")
        headers[key] = value
    body = options.get("body")
    if body is not None and (not isinstance(body, str) or len(body.encode("utf-8")) > MAX_FETCH_BYTES):
        raise ValueError("invalid_body")
    logical = client.build_request(method, url, headers=headers, content=body,
                                   extensions={"sni_hostname": host})
    return parsed, host, port, logical


def _approval_copy(request):
    # The callback can retain its preview while awaiting a decision. Keep the
    # actual method, URL, headers and body independent of that mutable object.
    return httpx.Request(request.method, request.url, headers=request.headers.raw,
                         content=request.content, extensions=dict(request.extensions))


def _checked_addresses(host, records):
    try:
        addresses = [ipaddress.ip_address(host)] if records is None else [
            ipaddress.ip_address(record[4][0]) for record in records]
    except ValueError as error:
        raise ValueError("invalid_url") from error
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("invalid_url")
    return addresses


def _literal(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _pinned_request(client, parsed, host, port, logical, addresses):
    address = addresses[0]
    ip_host = f"[{address}]" if address.version == 6 else str(address)
    pinned = urlunsplit((parsed.scheme, f"{ip_host}:{port}", parsed.path or "/", parsed.query, ""))
    return client.build_request(logical.method, pinned, headers=logical.headers, content=logical.content,
                                extensions={"sni_hostname": host})


def _result(response, raw):
    return {"status": response.status_code, "ok": 200 <= response.status_code < 300,
            "body": bytes(raw).decode("utf-8", "replace")}


def fetch_request_sync(url, options, *, resolver=socket.getaddrinfo, transport=None, timeout=10.0, authorize=None):
    """Legacy worker bridge; approve before DNS and pin every connection."""
    approval_error = None
    try:
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=timeout) as client:
            parsed, host, port, logical = _prepare_request(client, url, options)
            if authorize is not None:
                try:
                    authorize(_approval_copy(logical))
                except Exception as error:
                    approval_error = error
                    raise
            try:
                records = None if _literal(host) is not None else resolver(host, port, type=socket.SOCK_STREAM)
            except (OSError, ValueError) as error:
                raise ValueError("invalid_url") from error
            addresses = _checked_addresses(host, records)
            request = _pinned_request(client, parsed, host, port, logical, addresses)
            response = client.send(request, stream=True)
            try:
                if 300 <= response.status_code < 400:
                    raise ValueError("redirect_blocked")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_FETCH_BYTES:
                        raise ValueError("response_too_large")
                return _result(response, raw)
            finally:
                response.close()
    except httpx.HTTPError as error:
        if approval_error is not None:
            raise approval_error
        raise ValueError("fetch_failed") from error


async def fetch_request(url, options, *, timeout=10.0, authorize=None, resolver=socket.getaddrinfo, transport=None):
    """Await approval before DNS; cancellation closes the client/response.

    The approval wait is outside the network deadline. A synchronous resolver
    runs off the event loop; an async resolver is also supported for callers.
    """
    async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False, timeout=timeout) as client:
        parsed, host, port, logical = _prepare_request(client, url, options)
        if authorize is not None:
            await authorize(_approval_copy(logical))
        try:
            async with asyncio.timeout(timeout):
                records = None
                if _literal(host) is None:
                    try:
                        records = await asyncio.to_thread(resolver, host, port, type=socket.SOCK_STREAM)
                        if inspect.isawaitable(records):
                            records = await records
                    except (OSError, ValueError) as error:
                        raise ValueError("invalid_url") from error
                addresses = _checked_addresses(host, records)
                request = _pinned_request(client, parsed, host, port, logical, addresses)
                response = await client.send(request, stream=True)
                try:
                    if 300 <= response.status_code < 400:
                        raise ValueError("redirect_blocked")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > MAX_FETCH_BYTES:
                            raise ValueError("response_too_large")
                    return _result(response, raw)
                finally:
                    await response.aclose()
        except (httpx.HTTPError, TimeoutError) as error:
            raise ValueError("fetch_failed") from error
