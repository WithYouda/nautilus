"""Read the one v2 work bound to this question through its conversation owner."""
from __future__ import annotations

import json

from .harness_journal import HarnessJournalError, canonical
from .harness_model import HarnessTool, HarnessToolError
from .interactive_learning import answer_definitions


def select_artifact(snapshot, messages):
    attempt = snapshot.get('interactive_attempt') or {}
    if attempt and attempt.get('version') != 2:
        return None
    answer_id = attempt.get('answer_id') or snapshot.get('reply', {}).get('parent_answer_id')
    history_key = 'source_history_message_ids' if snapshot.get('context_compaction') else 'prompt_history_message_ids'
    if answer_id not in snapshot.get(history_key, []):
        return None
    answer = messages.get(answer_id) or {}
    for definition in answer.get('interactive', []):
        if ((definition.get('spec') or {}).get('version') == 2
                and (not attempt or attempt['digest'] == definition['digest'])):
            return {'kind': 'artifact_answer', 'answer_id': answer_id, 'digest': definition['digest']}
    return None


def _source_definition(database, conversation_id, snapshot, reference):
    source = database.fetchone(
        """SELECT m.id,m.status,m.content,r.config_snapshot_json FROM message m
           LEFT JOIN ai_run r ON r.response_message_id=m.id
           JOIN conversation c ON c.id=m.conversation_id AND c.deleted_at IS NULL
           WHERE m.id=? AND m.conversation_id=? AND m.role='assistant'""",
        (reference['answer_id'], conversation_id))
    if source is None:
        raise HarnessJournalError('artifact_source_unavailable')
    answer = {'id': source['id'], 'interactive': answer_definitions(source, json.loads(source['config_snapshot_json'] or '{}'))}
    if select_artifact(snapshot, {answer['id']: answer}) != reference:
        raise HarnessJournalError('artifact_source_unavailable')
    return next(item for item in answer['interactive'] if item['digest'] == reference['digest'])


def source_spec(database, conversation_id, snapshot, reference):
    return _source_definition(database, conversation_id, snapshot, reference)['spec']


class ArtifactRead:
    def __init__(self, chats, owner, run_id, reference, check):
        self.chats, self.owner, self.run_id = chats, owner, run_id
        self.reference, self.check = reference, check

    def bound(self, reference):
        self.check()
        run = self.chats.owned_run(self.owner, self.run_id)
        snapshot = json.loads(run['config_snapshot_json'])
        if (reference != self.reference or run.get('error_kind') == 'content_purged'
                or (snapshot.get('source_scope') or {}).get('purged')):
            raise HarnessJournalError('artifact_source_unavailable')
        # The existing projection checks answer completion, presentation policy,
        # content clearing, ownership, and the authoritative code digest.
        self.chats.owned_conversation(self.owner, run['conversation_id'])
        definition = _source_definition(self.chats.database, run['conversation_id'], snapshot, reference)
        return definition, (snapshot.get('interactive_attempt') or {}).get('state')

    def resolve(self, reference):
        definition, initial = self.bound(reference)
        return canonical({'answer_id': reference['answer_id'], 'digest': reference['digest'], 'spec': definition['spec'],
                          'submitted_state': initial})

    def tool(self, references, sources):
        def validate(args):
            if args != {}:
                raise HarnessToolError('此工具只读取本轮已选作品，无需参数')

        async def read(args):
            value = self.resolve(self.reference)
            references.admit(value, self.reference, sources=sources)
            return value

        return HarnessTool({'name': 'artifact_read',
            'description': '需要解释或修改当前交互作品时读取原定义、版本和本轮已提交的操作状态。状态是数据，普通问题不用调用。',
            'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}, validate, read)
