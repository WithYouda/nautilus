"""Explicit picture actions from an owned study room."""
import asyncio
import hashlib
from io import BytesIO
import re
import socket
from typing import Literal
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..dependencies import current_identity
from ..learning_domain import DomainError
from ..material_files import prepare_material_file
from ..search_script_http import _checked_addresses, _literal, _pinned_request, _prepare_request

router = APIRouter()
Kind = Literal['conversation', 'discussion']
MAX_BYTES = 32 * 1024 * 1024
RASTERS = {'PNG': 'image/png', 'JPEG': 'image/jpeg', 'WEBP': 'image/webp', 'GIF': 'image/gif', 'AVIF': 'image/avif'}
HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Content-Disposition': 'attachment'}


class RemoteImage(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


def _recorded_image(service, identity, kind, room, url):
    service.owned_scope(identity, kind, room)
    if kind == 'conversation':
        rows = service.conversations.database.fetchall(
            "SELECT content, reasoning_content FROM message WHERE conversation_id=? AND role='assistant' "
            "AND (instr(content, ?) OR instr(reasoning_content, ?))", (room, url, url))
    else:
        rows = service.db.fetchall(
            "SELECT assistant_content, reasoning_content FROM learning_discussion_turn WHERE discussion_id=? "
            "AND (instr(assistant_content, ?) OR instr(reasoning_content, ?))", (room, url, url))
    # Match the whole inline image destination, including the optional Markdown title.
    dest = re.escape(url)
    pattern = re.compile(r'!\[(?:\\.|[^\]\\\n])*\]\(\s*(?:<' + dest + '>|' + dest + r''')(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'))?\s*\)''')
    for row in rows:
        for body in row:
            for paragraph in _prose(body or ''):
                if pattern.search(paragraph):
                    return
    raise DomainError('image_not_in_answer', 404)


def _prose(text):
    fence = None
    for line in text.splitlines():
        mark = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if fence:
            if mark and mark[1][0] == fence[0] and len(mark[1]) >= len(fence) and not mark[2].strip():
                fence = None
        elif mark:
            fence = mark[1]
        elif not re.match(r'^(?: {4}|\t)', line):
            yield re.sub(r'(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)', '', line)


def _raster_type(raw):
    from PIL import Image
    with Image.open(BytesIO(raw)) as image:
        mime = RASTERS.get(image.format)
        if not mime or image.width * image.height > 32_000_000:
            raise ValueError('unsupported_image')
        image.verify()
        return mime


async def read_remote_image(url, *, transport=None, resolver=socket.getaddrinfo):
    # Never inherit cookies, credentials, environment proxies or redirect policy.
    # Validate DNS on every hop, keep Host/TLS name, and connect to the checked IP.
    async with asyncio.timeout(12), httpx.AsyncClient(trust_env=False, transport=transport, follow_redirects=False) as client:
        for _ in range(4):
            client.cookies.clear()
            parsed, host, port, logical = _prepare_request(client, url, {'headers': {'Accept': 'image/*', 'Accept-Encoding': 'identity'}})
            if port != (443 if parsed.scheme == 'https' else 80):
                raise ValueError('invalid_port')
            records = None if _literal(host) else await asyncio.to_thread(resolver, host, port, type=socket.SOCK_STREAM)
            addresses = _checked_addresses(host, records)
            if any(a.is_multicast or a.is_reserved or a.is_unspecified or a.is_link_local or a.is_loopback for a in addresses):
                raise ValueError('invalid_address')
            req = _pinned_request(client, parsed, host, port, logical, addresses)
            response = await client.send(req, stream=True)
            try:
                if response.is_redirect and response.headers.get('location'):
                    url = urljoin(url, response.headers['location'])
                    continue
                response.raise_for_status()
                if response.status_code != 200 or response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise ValueError('invalid_response')
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(raw) + len(chunk) > MAX_BYTES:
                        raise ValueError('image_too_large')
                    raw.extend(chunk)
                mime = await asyncio.to_thread(_raster_type, raw)
                return bytes(raw), mime
            finally:
                await response.aclose()
    raise ValueError('too_many_redirects')


@router.post('/{kind}/{room}/answer-image')
async def answer_image(kind: Kind, room: str, payload: RemoteImage, request: Request, identity=Depends(current_identity)):
    service = request.app.state.materials
    try:
        with service.lock:
            _recorded_image(service, identity, kind, room, payload.url)
        raw, mime = await read_remote_image(payload.url)
        with service.lock:
            _recorded_image(service, identity, kind, room, payload.url)
        return Response(raw, media_type=mime, headers=HEADERS)
    except DomainError as error:
        raise HTTPException(error.status, error.code) from error
    except (ValueError, OSError, SyntaxError, EOFError, httpx.HTTPError, TimeoutError) as error:
        raise HTTPException(422, 'image_unavailable') from error


@router.get('/library/versions/{version_id}/image')
def library_image(version_id: str, request: Request, identity=Depends(current_identity)):
    service = request.app.state.materials
    with service.lock:
        owner = service.learning.principal(identity).owner_id
        version = service.db.fetchone(
            'SELECT m.* FROM learning_task_material m JOIN learning_material_library l '
            'ON l.owner_id=m.owner_id AND l.material_id=m.material_id WHERE m.owner_id=? AND m.id=? '
            'AND l.removed_at IS NULL AND m.purged_at IS NULL', (owner, version_id))
        if version:
            original = service.db.fetchone(
                'SELECT o.content,o.media_type FROM learning_material_original o JOIN learning_task_material m '
                'ON m.id=o.version_id WHERE m.owner_id=? AND o.version_id=? AND m.material_id=? AND m.purged_at IS NULL '
                'AND o.purged_at IS NULL AND o.content IS NOT NULL', (owner, service.original_version_id(dict(version)), version['material_id']))
            if original and original['media_type'] in RASTERS.values():
                return Response(original['content'], media_type=original['media_type'], headers=HEADERS)
    raise HTTPException(404, 'material_not_found')


@router.post('/{kind}/{room}/save-image')
async def save_image(kind: Kind, room: str, destination: Literal['room', 'library'], request: Request, identity=Depends(current_identity)):
    service = request.app.state.materials
    try:
        service.owned_scope(identity, kind, room)
        name = unquote(request.headers.get('x-filename', '')).replace('\\', '/').split('/')[-1]
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BYTES:
                raise HTTPException(413, 'image_too_large')
            raw.extend(chunk)
        data = bytes(raw)
        prepared = await run_in_threadpool(prepare_material_file, name, data)
        if prepared['input_kind'] != 'image':
            raise HTTPException(422, 'material_file_unsupported')
        def publish():
            digest = hashlib.sha256(data).hexdigest()
            with service.lock:
                versions = service.list(identity, kind, room)['versions']
                existing = next((v for v in versions if v.get('original') and v['original']['sha256'] == digest
                                 and (v.get('attachment') or {}).get('origin') == 'uploaded'), None)
                if existing:
                    if destination == 'library' and not existing['library']:
                        service.store_in_library(identity, kind, room, existing['material_id'])
                        existing['library'] = True
                    return existing
                return service.create(identity, kind, room, title=name, content=prepared['content'],
                                      original=(data, name, prepared['media_type']), file_metadata=prepared,
                                      save_to_library=destination == 'library')
        return await run_in_threadpool(publish)
    except DomainError as error:
        raise HTTPException(error.status, error.code) from error
