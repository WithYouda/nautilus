"""Bind durable execution to the application's existing conversation records."""
from __future__ import annotations

from contextlib import nullcontext
import json
import logging

from .conversation_prompt import reload as reload_prompt
from .harness_artifact import ArtifactRead
from .harness_journal import HarnessJournal, HarnessJournalError, digest, rejected_output
from .harness_references import HarnessReferences, PromptReference


logger = logging.getLogger('nautilus.harness')


def recover_device_runs(chats):
    """Reconcile local ownership and committed answers; startup never dispatches AI."""
    materials = chats.materials
    stale = materials.db.fetchall("""SELECT owner_id,id FROM learning_harness_run
        WHERE writer_token IS NOT NULL AND state IN ('queued','running')""")
    for run in stale:
        # Construction uses the lifetime workspace lock to release a prior
        # process's lease. It does not decode prompt bodies or claim a writer.
        HarnessJournal(materials.db, materials.workspace_gate, owner=run['owner_id'], run_id=run['id'],
                       check=lambda: None, bodies_authorized=True)

    for row in materials.db.fetchall("SELECT owner_id,id FROM learning_harness_run WHERE scope_kind='conversation' AND state='succeeded' AND header_json IS NOT NULL"):
        saved = chats.database.fetchone("""WITH RECURSIVE versions AS (
            SELECT id,response_message_id,conversation_id,status,error_kind,config_snapshot_json,0 AS depth
            FROM ai_run WHERE id=? AND identity_id=?
            UNION ALL
            SELECT r.id,r.response_message_id,r.conversation_id,r.status,r.error_kind,r.config_snapshot_json,v.depth+1
            FROM versions v JOIN message m ON m.conversation_id=v.conversation_id
                AND m.client_message_id='continue:' || v.response_message_id
            JOIN ai_run r ON r.response_message_id=m.id AND r.identity_id=?
        ) SELECT * FROM versions ORDER BY depth DESC LIMIT 1""", (row['id'], row['owner_id'], row['owner_id']))
        executor = json.loads(saved['config_snapshot_json']).get('executor', {}) if saved else {}
        if executor.get('persistence') != 'references':
            continue
        rejected = saved['status'] == 'failed' and rejected_output(saved['error_kind'], coach=executor.get('coach_contract') == 1)
        if saved['status'] != 'succeeded' and not rejected:
            continue
        try:
            journal = HarnessJournal(materials.db, materials.workspace_gate, owner=row['owner_id'], run_id=row['id'],
                                     check=lambda: None, bodies_authorized=True)
            if rejected:
                journal.reject_publication()
            else:
                journal.retire_content()
        except Exception:
            logger.warning('Committed harness replay cleanup remains pending for run %s', row['id'])


def prepare(chats, state, provider, messages, toolset, check, checker=None, *, progress=None, edit_result=None):
    run = chats.owned_run(state.identity_id, state.run_id)
    snapshot = json.loads(run['config_snapshot_json'])
    previous = snapshot.get('executor') or {}
    coach = bool(snapshot.get('coach'))
    if coach and previous.get('coach_contract') != 1:
        return {}
    if coach and toolset is not None:
        raise HarnessJournalError('coach_tools_unavailable')
    materials = chats.materials
    identity = dict(chats.database.fetchone('SELECT * FROM local_identity WHERE id=?', (state.identity_id,)))
    materials.owned_scope(identity, 'conversation', state.conversation_id)
    restored = reload_prompt(chats, state.identity_id, state.run_id)
    initial = toolset.prompt_with(restored['messages']) if toolset else restored['messages']
    actual = toolset.messages if toolset else messages
    if digest(initial) != digest(actual):
        raise HarnessJournalError('prompt_reference_mismatch')
    prompt = PromptReference(state.run_id, provider, lambda: initial, check=check, sources=restored['sources'])
    resolvers = {'run_prompt': prompt.resolve}
    if toolset and toolset.knowledge:
        resolvers['knowledge_result'] = toolset.knowledge.resolve_result_reference
    artifact = None
    if not coach and restored['artifact']:
        artifact = ArtifactRead(chats, state.identity_id, state.run_id, restored['artifact'], check)
        resolvers['artifact_answer'] = artifact.resolve
    references = HarnessReferences(resolvers, check=check)
    journal = HarnessJournal(materials.db, materials.workspace_gate, owner=state.identity_id,
                             run_id=state.run_id, check=check, bodies_authorized=True, references=references)
    executor = {'kind': 'deepseek_core', 'adapter_version': 2, 'persistence': 'references',
                'prompt_schema_version': 1,
                'policy_time': toolset.policy_time if toolset else None,
                'policy_query': toolset.policy_query if toolset else None}
    tools = []
    from .generative_ui import generation_allowed
    from .artifact_revision import ArtifactRevision, CONTRACT, revision_prompt
    from .artifact_creation import ArtifactCreation, creation_prompt
    if coach:
        executor.update(coach_contract=1, adapter_version=previous['adapter_version'])
    allow_span = previous.get('adapter_version', 2) >= 12
    inline_checks = previous.get('adapter_version', 2) >= 22
    correct_revision_stop = previous.get('adapter_version', 2) >= 21
    typed_actions = previous.get('adapter_version', 2) >= 18
    visible_guidance = previous.get('adapter_version', 2) >= 20
    task_guidance = previous.get('adapter_version', 2) >= 17
    window_enabled = not coach and previous.get('adapter_version', 2) >= 5
    if window_enabled:
        executor['adapter_version'] = previous['adapter_version']
    checked_work = not coach and checker is not None and generation_allowed(snapshot)
    creator = None
    compact = False
    available_work_tools = None
    if checked_work and previous.get('adapter_version', 2) >= 4:
        creator = ArtifactCreation(journal, checker, check, allow_span=allow_span, task_guidance=task_guidance,
                                   progress=progress, typed_actions=typed_actions, visible_guidance=visible_guidance)
        executor.update(adapter_version=previous['adapter_version'], creation_contract=CONTRACT)
    if artifact:
        tools.append(artifact.tool(references, restored['sources']))
        if checked_work:
            # Previously started runs retain their original model tools and prompt.
            local_edits = not previous.get('artifact_contract') or previous.get('adapter_version', 2) >= 3
            executor['adapter_version'] = previous['adapter_version'] if creator or previous.get('adapter_version', 2) >= 26 else 3 if local_edits else 2
            state.artifact_revision = ArtifactRevision(artifact, journal, checker, local_edits=local_edits, creator=creator,
                                                       allow_span=allow_span, numbered_checks=typed_actions or previous.get('adapter_version') in (13, 14),
                                                       locate_source=previous.get('adapter_version') == 14, task_guidance=task_guidance,
                                                       explain_check_state=previous.get('adapter_version', 2) >= 19,
                                                       progress=progress, typed_actions=typed_actions, visible_guidance=visible_guidance,
                                                       edit_result=edit_result, guide_candidate=correct_revision_stop, inline_checks=inline_checks,
                                                       recover_output=previous.get('adapter_version', 2) >= 24)
            tools.extend(state.artifact_revision.tools())
            executor['artifact_contract'] = CONTRACT
            if not previous.get('artifact_contract'):
                initial = revision_prompt(initial, local_edits=local_edits, inline_checks=inline_checks,
                                          focused_checks=previous.get('adapter_version', 2) >= 23)
        executor['artifact_source'] = artifact.reference
    elif creator:
        state.artifact_revision = creator
        compact = (snapshot.get('presentation') or {}).get('mode', 'model') == 'model'
        create = creator.tool(compact=compact)
        tools.append(create)
        if compact:
            repair = creator.tool(repair=True)
            tools.append(repair)
            available_work_tools = lambda: [create.schema, repair.schema] if creator.started() else [create.schema]
    if creator and previous.get('adapter_version', 2) >= 15:
        from .artifact_tool_policy import ArtifactToolPolicy
        policy = ArtifactToolPolicy(journal, tools)
        tools, available_work_tools = policy.tools, policy.available
    extra_tools = []
    if not coach and previous.get('adapter_version', 2) >= 25 and (snapshot.get('source_scope') or {}).get('mode') != 'only':
        from .harness_image import has_image_model, image_tool
        fresh = previous.get('persistence') == 'memory'
        hosted = getattr(provider, 'hosted_image_enabled', False)
        fallback = hosted and has_image_model(chats, state.identity_id) if fresh else previous.get('hosted_image_fallback', False)
        if fallback:
            # Keep the original step budget when resuming, even if device preferences changed.
            executor['hosted_image_fallback'] = True
            if hosted:
                provider.hosted_image_fallback = True
                provider.hosted_image_enabled = not fresh and any(
                    effect['tool_name'] == 'generate_image' and (effect['state'] == 'unknown'
                    or effect['result_json'] and json.loads(effect['result_json']).get('is_error'))
                    for effect in journal.effects(results_for='generate_image'))
        image = image_tool(chats, state.identity_id, 'conversation', state.conversation_id, journal,
                           provider._transport, provider=provider)
        extra_tools.append(image)
    if not coach and previous.get('adapter_version', 2) >= 26:
        from .harness_study_tools import room_tools
        from .study_tool_client import accepted_client_tools
        client_tools = (sorted(accepted_client_tools.get()) if previous.get('persistence') == 'memory'
                        else previous.get('client_tools', []))
        if client_tools:
            executor['client_tools'] = client_tools
        extra_tools.extend(room_tools(chats, state.identity_id, 'conversation', state.conversation_id, journal,
                                      source_only=(snapshot.get('source_scope') or {}).get('mode') == 'only',
                                      client_tools=client_tools, waiting=getattr(state, 'wait_for_user', nullcontext)))
    if extra_tools:
        tools = [*tools, *extra_tools]
        if available_work_tools:
            available_artifacts = available_work_tools
            available_work_tools = lambda: [*available_artifacts(), *(tool.schema for tool in extra_tools)]
    if creator and not previous.get('creation_contract'):
        initial = creation_prompt(initial, compact=compact)
    if toolset and state.artifact_revision:
        toolset.messages = initial
    with chats.database.transaction() as connection:
        connection.execute("UPDATE ai_run SET config_snapshot_json=json_patch(config_snapshot_json,?) WHERE id=? AND identity_id=? AND status='running'",
                           (json.dumps({'executor': executor}), state.run_id, state.identity_id))
    state.harness_journal = journal

    async def recover_prompt():
        nonlocal initial
        from .conversations import ConversationError
        from .providers import ProviderError
        try:
            updated = await state.recover_context()
        except ConversationError as error:
            raise ProviderError(str(error), kind='context_compaction') from error
        if updated is None:
            return None
        initial = toolset.replace_prompt(updated) if toolset else updated
        prompt.refresh(references)
        return initial

    def trace():
        check()
        output_run = getattr(state, 'continuation_output_run_id', None) or state.run_id
        current = json.loads(chats.owned_run(state.identity_id, output_run)['config_snapshot_json'])
        value = current.get('search_trace') or {'mode': 'off', 'status': 'off', 'items': []}
        return {**value, 'requests': value.get('requests', [])}

    file_name = None
    if artifact:
        title = chats.owned_conversation(state.identity_id, state.conversation_id)['title'] or '作品'
        file_name = title if title.lower().endswith('.html') else title + '.html'
    return {'edit_file_name': file_name, 'messages': initial, 'tools': tools, 'available_work_tools':available_work_tools,
            'hosted_image_fallback': executor.get('hosted_image_fallback', False),
            'result_window':window_enabled, 'pressure_only':previous.get('adapter_version',2) >= 6,
            'scoped_receipts':previous.get('adapter_version',2)>=8,
            'whole_steps':not coach and previous.get('adapter_version',2)>=9,
            'search_tool_version':('4' if previous.get('adapter_version',2)>=16 else
                                   '3' if previous.get('adapter_version',2)>=11 else
                                   '2' if previous.get('adapter_version',2)>=10 else '1'),
            'resume_state':state.artifact_revision.continuation_state if state.artifact_revision and previous.get('adapter_version',2)>=7 else None,
            'pending_delivery': (state.artifact_revision.stop_correction if artifact and checked_work
                                 and correct_revision_stop else None),
            'context_tokens':((snapshot.get('model') or {}).get('capabilities') or {}).get('max_context_tokens'),
            'pressure_policy':snapshot.get('context_pressure_policy'),
            'recover_prompt':recover_prompt if getattr(state, 'recover_context', None) else None,
            'journal': journal, 'scope_kind': 'conversation', 'scope_id': state.conversation_id,
            'sources': restored['sources'], 'prompt_reference': prompt, 'restore_trace': trace,
            'binding': {'application_run_id': state.run_id,
                        'provider': snapshot['provider'], 'credential': snapshot['credential'],
                        **({'artifact_source': artifact.reference} if artifact else {})}}
