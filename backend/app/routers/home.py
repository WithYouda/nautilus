"""Read-only homepage projections and explicitly operated stopwatch."""
from datetime import date, datetime
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from ..dependencies import current_identity
from ..learning_domain import DomainError
from ..learning_room import LearningRoomService
from ..delayed_follow_up import DelayedFollowUpService
from ..conversations import ConversationError
from ..study_clock import instant, zone


def private(response: Response):
    response.headers['Cache-Control'] = 'no-store'

router = APIRouter(prefix='/api/learning/home', dependencies=[Depends(private)])
ERRORS = {'invalid_date_range': '请选择有效的起止日期。', 'invalid_timezone': '请选择有效时区。', 'version_conflict': '计时已在另一处更新，请刷新后操作。', 'invalid_duration': '请选择1分钟至23小时59分钟。', 'clock_state_conflict': '计时状态已变化，请刷新后操作。', 'clock_regression': '服务时间发生回退，请校准时间后重试。', 'idempotency_conflict': '重试内容已变化，请刷新后操作。'}

def invoke(method, *args):
    try: return method(*args)
    except DomainError as error:
        raise HTTPException(error.status, detail={'kind': error.code, 'message': ERRORS.get(error.code, '内容已变化，请重新读取。')}) from error

class ClockChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['start', 'restart', 'pause', 'resume', 'finish']
    duration_seconds: int | None = Field(default=None, ge=60, le=86340, strict=True)
    expected_revision: int = Field(ge=0)
    request_key: str = Field(min_length=1, max_length=200)

@router.get('/clock')
def clock(request: Request, identity=Depends(current_identity)):
    return invoke(request.app.state.study_clock.get, identity)

@router.post('/clock')
def change(payload: ClockChange, request: Request, identity=Depends(current_identity)):
    return invoke(request.app.state.study_clock.change, identity, payload.operation, payload.expected_revision, payload.request_key, payload.duration_seconds)

@router.get('/statistics')
def stats(request: Request, anchor: date, timezone: str = 'UTC', kind: Literal['day','week','month','year','range'] = 'week', end: date | None = None, identity=Depends(current_identity)):
    if not 1900 <= anchor.year <= 9998:
        raise HTTPException(422, '日期超出支持范围。')
    return invoke(request.app.state.study_clock.stats, identity, kind, anchor, timezone, end)


def resolve(app, identity, conversation_id, preview=True):
    chats, learning = app.conversations, app.learning
    chat = chats.owned_conversation(identity['id'], conversation_id)
    link = learning.database.fetchone('SELECT session_id FROM learning_room_conversation WHERE owner_id=? AND conversation_id=?', (identity['id'], conversation_id))
    brief = LearningRoomService(learning, chats).get(identity, link['session_id'])['brief'] if link else None
    if brief:
        task = learning.database.fetchone('SELECT a.status AS action_status,d.status AS delegation_status FROM learning_action a JOIN learning_delegation d ON d.owner_id=a.owner_id AND d.action_id=a.id WHERE a.owner_id=? AND d.id=?', (identity['id'], brief['delegation_id']))
        if task and (task['action_status'] != 'open' or task['delegation_status'] in ('completed','cancelled')):
            brief['history_only'] = True
    primary = chats.database.fetchone("SELECT target_id FROM conversation_link WHERE conversation_id=? AND link_role='primary'", (conversation_id,))
    messages = chats.list_messages(identity['id'], conversation_id)
    # The saved shared branch is authoritative. Reading the homepage never selects a branch.
    state = app.conversation_state.get(identity, 'conversation', conversation_id)
    if 'path_unavailable' in state['issues']:
        raise DomainError('not_found', 404)
    leaf = state['leaf_id']
    path = chats.message_path(messages, leaf) if leaf else messages
    reply = next((m for m in reversed(path) if m['role'] == 'assistant' and m['status'] == 'complete' and m['content'] and not (m.get('source_scope') or {}).get('purged')), None)
    anchor = {'conversation_id': conversation_id, 'leaf_id': leaf, 'paths': state['paths']}
    if brief: brief['path_anchor'] = anchor
    return {'conversation_id': conversation_id, 'title': chat['title'], 'scope': chat['context_scope'], 'target_id': primary['target_id'] if primary and chat['context_scope'] in ('task','plan') else None, 'brief': brief, 'anchor': anchor,
            'preview': {'message_id': reply['id'], 'content': reply['content']} if reply and preview else None}

@router.get('/resume/{conversation_id}')
def resume(conversation_id: str, request: Request, identity=Depends(current_identity)):
    try: return resolve(request.app.state, identity, conversation_id)
    except (DomainError, ConversationError): raise HTTPException(404, '原对话当前不可读取。') from None

@router.get('/overview')
def overview(request: Request, timezone: str = 'UTC', identity=Depends(current_identity)):
    app = request.app.state
    tz = invoke(zone, timezone)
    app.learning.principal(identity)
    db, owner = app.learning.database, identity['id']
    today = datetime.now(tz).date()
    arranged = []
    plans = db.fetchall('''SELECT p.id,p.title FROM learning_plan p JOIN learning_plan_commitment_state s ON s.owner_id=p.owner_id AND s.plan_id=p.id
        LEFT JOIN learning_goal g ON g.owner_id=p.owner_id AND g.id=p.goal_id
        WHERE p.owner_id=? AND p.status='active' AND (g.status IS NULL OR g.status IN ('active','hypothesis')) AND s.current_version_id IS NOT NULL''', (owner,))
    for plan in plans:
        view = app.commitments.data(identity, plan['id'])
        if view['route_status'] != 'active' or not view['current_version']: continue
        for item in view['current_version']['items']:
            if not item['due_at'] or item['status'] in ('skipped','deferred'): continue
            action = db.fetchone("SELECT title FROM learning_action WHERE owner_id=? AND id=? AND status!='cancelled'", (owner, item['action_id']))
            if not action: continue
            arranged.append({'id': item['id'], 'kind': 'task', 'title': action['title'], 'plan_id': plan['id'], 'plan_title': plan['title'], 'action_id': item['action_id'], 'due_at': item['due_at'], 'status': item['status'], 'estimate_min': item['estimate_min_minutes'], 'estimate_max': item['estimate_max_minutes']})
    for item in DelayedFollowUpService(app.learning).due_list(identity)['items']:
        if item.get('due_at') and item['is_due']:
            arranged.append({'id': item['id'], 'kind': 'review', 'title': '正则匹配判断 · 回访', 'due_at': item['due_at'], 'status': item['status'], 'plan_id': None, 'plan_title': None, 'action_id': None, 'estimate_min': None, 'estimate_max': None})
    arranged.sort(key=lambda i: (instant(i['due_at']), i['id']))
    current = [i for i in arranged if instant(i['due_at']).astimezone(tz).date() == today]
    overdue = [i for i in arranged if instant(i['due_at']).astimezone(tz).date() < today and i['status'] != 'completed']
    recent = None
    for chat in app.conversations.list_conversations(owner):
        if chat.get('conversation_role') == 'coach' or chat['status'] != 'active' or not chat['last_message_at'] or chat['context_scope'] != 'independent': continue
        try:
            candidate = resolve(app, identity, chat['id'])
            if candidate['brief'] and candidate['brief'].get('history_only'): continue
            recent = candidate; recent['title'] = chat['title']; break
        except (DomainError, ConversationError): continue
    return {'today': str(today), 'items': current, 'overdue': overdue, 'resume': recent}

@router.get('/conversations')
def conversations(request: Request, identity=Depends(current_identity)):
    app = request.app.state
    app.learning.principal(identity)
    owner = identity['id']
    linked = {r['conversation_id'] for r in app.learning.database.fetchall('SELECT conversation_id FROM learning_room_conversation WHERE owner_id=?', (owner,))}
    items = [{'id': c['id'], 'title': c['title'], 'kind': 'coach' if c.get('conversation_role') == 'coach' else 'task' if c['id'] in linked or c['context_scope']=='task' else 'independent', 'status': c['status'], 'last_at': c['last_message_at'] or c['created_at']} for c in app.conversations.list_conversations(owner)]
    discussions = app.learning.database.fetchall('''SELECT d.id,d.title,d.created_at,MAX(COALESCE(t.finished_at,t.created_at)) AS last_at
        FROM learning_question_discussion d LEFT JOIN learning_discussion_turn t ON t.discussion_id=d.id AND t.status!='purged'
        WHERE d.owner_id=? AND d.purged_at IS NULL GROUP BY d.id''', (owner,))
    items.extend({'id': d['id'], 'title': d['title'] or '题目讨论', 'kind': 'discussion', 'status': 'active', 'last_at': d['last_at'] or d['created_at']} for d in discussions)
    items.sort(key=lambda x:(instant(x['last_at']),x['id']),reverse=True)
    return {'items': items}
