"""Learner-owned documents, workspace approvals, and external note-service grants."""
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .. import study_mcp, study_workspace
from ..credentials import CredentialError
from ..dependencies import current_identity
from ..harness_journal import digest, erase_sources
from ..harness_local_library import mcp_key
from ..harness_model import HarnessToolError
from ..learning_domain import DomainError
from .home import private


router = APIRouter(prefix='/api/study-tools', dependencies=[Depends(private)])


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Workspace(Body):
    root: str = Field(min_length=1, max_length=4096)
    allow_proposals: bool = False


class Skill(Body):
    name: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=16000)
    enabled: bool = False


class SkillPatch(Body):
    enabled: bool


class MemoryTopic(Body):
    topic: str = Field(min_length=1, max_length=100)


class Endpoint(Body):
    url: str = Field(min_length=1, max_length=2048)
    token: SecretStr | None = Field(default=None, max_length=4096)


class Selection(Body):
    role: str = Field(min_length=1, max_length=40)
    remote: str = Field(min_length=1, max_length=128)


class Service(Endpoint):
    name: str = Field(min_length=1, max_length=80)
    bindings: dict[str, str] = Field(default_factory=dict, max_length=8)
    selections: list[Selection] = Field(default_factory=list, max_length=24)


def owned(request: Request, identity=Depends(current_identity)):
    owner = request.app.state.learning.principal(identity).owner_id
    return request.app.state.conversations, owner


def invoke(func, *args):
    try:
        return func(*args)
    except DomainError as error:
        raise HTTPException(error.status, detail='工作区或待审文件不可用。') from None
    except (OSError, UnicodeError, CredentialError):
        raise HTTPException(409, detail='无法访问所选文件或本机配置。') from None
    except HarnessToolError as error:
        raise HTTPException(409, detail=str(error)) from None


@router.get('')
def overview(context=Depends(owned)):
    chats, owner = context
    db = chats.materials.db
    def rows(sql):
        return [dict(r) for r in db.fetchall(sql, (owner,))]
    with db._lock:
        workspaces = rows('SELECT root,allow_proposals FROM learning_tool_workspace WHERE owner_id=?')
        servers = rows('SELECT id,name,bindings FROM learning_tool_mcp WHERE owner_id=? ORDER BY name,id')
        for server in servers:
            grants = json.loads(server.pop('bindings'))
            server['selections'] = [{k: g[k] for k in ('remote', 'role')} for g in grants]
            server['bindings'] = {g['role']: g['remote'] for g in grants}
        return {
            'memories': rows('SELECT topic,content,updated_at FROM learning_tool_memory WHERE owner_id=? ORDER BY updated_at DESC'),
            'skills': rows('SELECT id,name,content,enabled FROM learning_tool_skill WHERE owner_id=? ORDER BY name,id'),
            'workspace': workspaces[0] if workspaces else None,
            'proposals': rows('SELECT id,path,content FROM learning_tool_file_proposal WHERE owner_id=? ORDER BY rowid'),
            'servers': servers}


@router.post('/memories/remove')
def remove_memory(payload: MemoryTopic, context=Depends(owned)):
    chats, owner = context
    with chats.materials.db.transaction(immediate=True) as c:
        c.execute('DELETE FROM learning_tool_memory WHERE owner_id=? AND topic=?', (owner, payload.topic))
        erase_sources(c, owner, [('study_memory', digest(payload.topic))], replay_only=True)
    return {'ok': True}


@router.post('/skills')
def add_skill(payload: Skill, context=Depends(owned)):
    chats, owner = context
    identifier = uuid4().hex
    with chats.materials.db.transaction(immediate=True) as c:
        c.execute('INSERT INTO learning_tool_skill VALUES (?,?,?,?,?)',
                  (owner, identifier, payload.name, payload.content, payload.enabled))
    return {'id': identifier}


@router.patch('/skills/{identifier}')
def toggle_skill(identifier: str, payload: SkillPatch, context=Depends(owned)):
    chats, owner = context
    with chats.materials.db.transaction(immediate=True) as c:
        if not c.execute('UPDATE learning_tool_skill SET enabled=? WHERE owner_id=? AND id=?',
                         (payload.enabled, owner, identifier)).rowcount:
            raise HTTPException(404, detail='技能不存在。')
        if not payload.enabled:
            erase_sources(c, owner, [('study_skill', identifier)], replay_only=True)
    return {'ok': True}


@router.delete('/skills/{identifier}')
def remove_skill(identifier: str, context=Depends(owned)):
    chats, owner = context
    with chats.materials.db.transaction(immediate=True) as c:
        c.execute('DELETE FROM learning_tool_skill WHERE owner_id=? AND id=?', (owner, identifier))
        erase_sources(c, owner, [('study_skill', identifier)], replay_only=True)
    return {'ok': True}


@router.put('/workspace')
def set_workspace(payload: Workspace, context=Depends(owned)):
    chats, owner = context
    invoke(study_workspace.select_workspace, chats, owner, payload.root, payload.allow_proposals)
    return {'ok': True}


@router.delete('/workspace')
def disconnect_workspace(context=Depends(owned)):
    chats, owner = context
    with chats.materials.db.transaction(immediate=True) as c:
        row = c.execute('SELECT grant_id FROM learning_tool_workspace WHERE owner_id=?', (owner,)).fetchone()
        c.execute('DELETE FROM learning_tool_workspace WHERE owner_id=?', (owner,))
        if row:
            erase_sources(c, owner, [('study_workspace', row['grant_id'])], replay_only=True)
    return {'ok': True}


@router.post('/proposals/{identifier}/approve')
def approve(identifier: str, context=Depends(owned)):
    return invoke(study_workspace.approve, *context, identifier)


@router.delete('/proposals/{identifier}')
def discard(identifier: str, context=Depends(owned)):
    chats, owner = context
    with chats.materials.db.transaction(immediate=True) as c:
        c.execute('DELETE FROM learning_tool_file_proposal WHERE owner_id=? AND id=?', (owner, identifier))
    return {'ok': True}


async def discover(payload, chats):
    token = payload.token.get_secret_value() if payload.token else None
    try:
        async with study_mcp.connect(payload.url, token, chats.search_service.transport) as connection:
            return await connection.bindings()
    except HarnessToolError as error:
        raise HTTPException(422, detail=str(error)) from None


@router.post('/mcp/discover')
async def discover_mcp(payload: Endpoint, context=Depends(owned)):
    listing = await discover(payload, context[0])
    return {'tools': {n: list(roles) for n, roles in listing.items()}, 'schemas': listing}


@router.post('/mcp')
async def add_service(payload: Service, context=Depends(owned)):
    chats, owner = context
    selected = [(s.role, s.remote) for s in payload.selections] + list(payload.bindings.items())
    if not selected or len(selected) > 24 or len({remote for _, remote in selected}) != len(selected):
        raise HTTPException(422, detail='请选择不同的学习工具。')
    listing = await discover(payload, chats)
    grants = []
    for role, remote in selected:
        schema = listing.get(remote, {}).get(role)
        if schema is None:
            raise HTTPException(422, detail='所选工具不符合该学习操作的输入范围。')
        grants.append({'role': role, 'remote': remote, 'schema': schema})
    identifier = uuid4().hex
    key = mcp_key(owner, identifier)
    config = {'url': payload.url, 'token': payload.token.get_secret_value() if payload.token else None}
    with chats.materials.db._lock:
        invoke(chats.credentials.set, key, json.dumps(config))
        try:
            with chats.materials.db.transaction(immediate=True) as c:
                c.execute('INSERT INTO learning_tool_mcp VALUES (?,?,?,?)',
                          (owner, identifier, payload.name, json.dumps(grants)))
        except BaseException:
            chats.credentials.delete(key)
            raise
    return {'id': identifier}


@router.delete('/mcp/{identifier}')
def remove_service(identifier: str, context=Depends(owned)):
    chats, owner = context
    with chats.materials.db._lock:
        with chats.materials.db.transaction(immediate=True) as c:
            c.execute('DELETE FROM learning_tool_mcp WHERE owner_id=? AND id=?', (owner, identifier))
            erase_sources(c, owner, [('study_mcp', identifier)], replay_only=True)
        invoke(chats.credentials.delete, mcp_key(owner, identifier))
    return {'ok': True}
