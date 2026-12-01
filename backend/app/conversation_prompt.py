"""One prompt assembly path for live runs and owned immutable run references."""
from __future__ import annotations

import json

from .conversations import ConversationConflict


def assemble(chats, owner, prepared):
    snapshot = json.loads(prepared['run']['config_snapshot_json'])
    search = prepared.get('search_run')
    messages = chats.build_prompt(prepared['history'], prepared['context'],
                                 base_prompt=snapshot.get('chat_prompt'),
                                 search_enabled=bool(search and search.selection['mode'] != 'off'))
    coach = snapshot.get('coach')
    if coach:
        from .coach_conversation import coach_prompt
        messages = coach_prompt(prepared['history'], prepared['context'], coach)
    if prepared.get('material_prompt'):
        messages[0]['content'] += '\n' + prepared['material_prompt']
    from .help_records import HELP_PROMPTS
    help_kind = snapshot.get('help_request', {}).get('kind')
    if help_kind in HELP_PROMPTS:
        messages[0] = {**messages[0], 'content': messages[0]['content'] + '\n' + HELP_PROMPTS[help_kind]}
    if snapshot.get('teaching'):
        from .teaching_runtime import add_prompt
        messages = add_prompt(messages, snapshot['teaching'], prepared.get('teaching_attempt_texts'),
                              prepared.get('teaching_answer_texts'))
    if chats.personas:
        messages = chats.personas.add_prompt(owner, messages, snapshot.get('persona'))
    return messages


def reload(chats, owner, run_id):
    """Reconstruct original text from existing message, context and material owners.

    No current conversation path, new profile, live note contents or model call is
    substituted for the recorded request. Missing references stop reconstruction.
    """
    run = chats.owned_run(owner, run_id)
    chats.owned_conversation(owner, run['conversation_id'])
    snapshot = json.loads(run['config_snapshot_json'])
    if (snapshot.get('prompt_schema_version') != 1 or snapshot.get('source_scope', {}) and
            snapshot['source_scope'].get('purged') or run.get('error_kind') == 'content_purged'):
        raise ConversationConflict('本轮原始上下文已不可用')
    history_ids = snapshot.get('prompt_history_message_ids')
    source_ids = snapshot.get('source_history_message_ids', [])
    if not isinstance(history_ids, list) or not isinstance(source_ids, list):
        raise ConversationConflict('本轮缺少可靠的上下文引用')
    by_id = {item['id']: item for item in chats.list_messages(owner, run['conversation_id'])}
    question_id = snapshot.get('reply', {}).get('question_id')
    if any(identifier not in by_id for identifier in [*history_ids, *source_ids, question_id]):
        raise ConversationConflict('本轮引用的消息已不可用')
    if any((by_id[identifier].get('source_scope') or {}).get('purged') for identifier in [*history_ids, *source_ids, question_id]):
        raise ConversationConflict('本轮引用的内容已清除')
    history = [chats._history_message(chats.database.connection, by_id[identifier],
                                    snapshot.get('prompt_replay_tools', False)) for identifier in history_ids]
    question = by_id[question_id]
    if question['role'] != 'user':
        raise ConversationConflict('本轮原问题已不可用')
    history.append({'role': 'user', 'content': question['content'],
                    '_attachment_version_ids': snapshot.get('attachment_version_ids', [])})
    context_row = chats.database.fetchone('SELECT payload FROM context_snapshot WHERE id=? AND conversation_id=?',
                                          (run['context_snapshot_id'], run['conversation_id']))
    if context_row is None:
        raise ConversationConflict('本轮学习上下文已不可用')
    context = json.loads(context_row['payload']) or None
    frozen = None
    source = snapshot.get('source_scope')
    selection = snapshot.get('source_request') or {'mode': 'unspecified', 'version_ids': []}
    if source and source.get('mode') != 'unspecified':
        selection = {**selection, 'conflict_policy': source['conflict_policy']}
        frozen = chats.materials.freeze({'id': owner}, 'conversation', run['conversation_id'], selection, _read_only=True)
        if source.get('knowledge_references'):
            frozen['knowledge_references'] = source['knowledge_references']
    from .search_service import SearchRun
    prepared = {'run': run, 'history': history, 'context': context,
                'search_run': SearchRun(snapshot.get('search_request') or {'mode': 'off'}, {}),
                'material_prompt': chats.materials.prompt(frozen, transcribed=bool(snapshot.get('auto_ocr_fallback'))) if frozen and frozen['mode'] != 'unspecified' else None,
                'teaching_answer_texts': {identifier: by_id[identifier]['content'] for identifier in source_ids
                                          if by_id[identifier]['role'] == 'assistant'},
                'teaching_attempt_texts': {identifier: by_id[identifier]['content'] for identifier in source_ids
                                           if by_id[identifier]['role'] == 'user'}}
    messages = assemble(chats, owner, prepared)
    if not snapshot.get('coach'):
        from .generative_ui import add_prompt
        presentation = snapshot.get('presentation') or {'mode': 'model', 'revision': 0}
        messages = add_prompt(messages, presentation, presentation.get('decision'), snapshot.get('interactive_attempt'))
    from .material_images import attach_material_images
    # Use the live path's removal of attachment-placement metadata as well.
    messages = attach_material_images(chats.materials, {'id': owner}, 'conversation', run['conversation_id'],
                                      frozen, messages, transcripts=snapshot.get('auto_ocr_pages', {})
                                      if snapshot.get('auto_ocr_fallback') else None)
    sources = {('conversation', run['conversation_id'])}
    if snapshot.get('coach'):
        from .coach_conversation_purge import execution_sources
        sources.update(execution_sources(chats, owner, run_id))
    if source and source.get('knowledge_base'):
        sources.add(('knowledge_scope', 'conversation:' + run['conversation_id']))
    for scope in [source, *(by_id[identifier].get('source_scope') for identifier in history_ids)]:
        sources.update(('material', identifier) for identifier in (scope or {}).get('material_ids', []))
    from .artifact_revision import CONTRACT, revision_prompt
    executor = snapshot.get('executor') or {}
    if executor.get('artifact_contract') == CONTRACT:
        messages = revision_prompt(messages, local_edits=executor.get('adapter_version', 2) >= 3,
                                   inline_checks=executor.get('adapter_version', 2) >= 22,
                                   focused_checks=executor.get('adapter_version', 2) >= 23)
    if executor.get('creation_contract') == CONTRACT:
        from .artifact_creation import creation_prompt
        compact = not executor.get('artifact_contract') and (snapshot.get('presentation') or {}).get('mode','model') == 'model'
        messages = creation_prompt(messages, compact=compact)
    from .harness_artifact import select_artifact
    return {'messages': messages, 'frozen_scope': frozen, 'artifact': select_artifact(snapshot, by_id), 'snapshot': snapshot, 'run': run,
            'sources': [{'kind': kind, 'id': identifier} for kind, identifier in sorted(sources)]}
