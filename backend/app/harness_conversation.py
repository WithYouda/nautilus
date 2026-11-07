"""Bind durable execution to the application's existing conversation records."""
from __future__ import annotations

import json
import logging

from .conversation_prompt import reload as reload_prompt
from .harness_artifact import ArtifactRead
from .harness_journal import HarnessJournal, HarnessJournalError, digest
from .harness_references import HarnessReferences, PromptReference


logger = logging.getLogger('nautilus.harness')


def retire_committed(chats):
    """Reconcile only already-saved answers after a crash in cleanup; never run AI."""
    materials = chats.materials
    for row in materials.db.fetchall("SELECT owner_id,id FROM learning_harness_run WHERE state='succeeded' AND header_json IS NOT NULL"):
        saved = chats.database.fetchone("SELECT config_snapshot_json FROM ai_run WHERE id=? AND identity_id=? AND status='succeeded'",
                                         (row['id'], row['owner_id']))
        if saved is None or json.loads(saved[0]).get('executor', {}).get('persistence') != 'references':
            continue
        try:
            journal = HarnessJournal(materials.db, materials.workspace_gate, owner=row['owner_id'], run_id=row['id'],
                                     check=lambda: None, bodies_authorized=True)
            journal.retire_content()
        except Exception:
            logger.warning('Committed harness replay cleanup remains pending for run %s', row['id'])


def prepare(chats, state, provider, messages, toolset, check):
    run = chats.owned_run(state.identity_id, state.run_id)
    snapshot = json.loads(run['config_snapshot_json'])
    # These routes keep their existing behavior until their dedicated host and
    # source contracts join the durable adapter; no transient image is copied.
    if snapshot.get('coach') or any(message.get('_images') for message in messages):
        return {}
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
    if restored['artifact']:
        artifact = ArtifactRead(chats, state.identity_id, state.run_id, restored['artifact'], check)
        resolvers['artifact_answer'] = artifact.resolve
    references = HarnessReferences(resolvers, check=check)
    journal = HarnessJournal(materials.db, materials.workspace_gate, owner=state.identity_id,
                             run_id=state.run_id, check=check, bodies_authorized=True, references=references)
    executor = {'kind': 'deepseek_core', 'adapter_version': 2, 'persistence': 'references',
                'prompt_schema_version': 1,
                'policy_time': toolset.policy_time if toolset else None,
                'policy_query': toolset.policy_query if toolset else None}
    if artifact:
        executor['artifact_source'] = artifact.reference
    with chats.database.transaction() as connection:
        connection.execute("UPDATE ai_run SET config_snapshot_json=json_patch(config_snapshot_json,?) WHERE id=? AND identity_id=? AND status='running'",
                           (json.dumps({'executor': executor}), state.run_id, state.identity_id))
    state.harness_journal = journal

    def trace():
        check()
        current = json.loads(chats.owned_run(state.identity_id, state.run_id)['config_snapshot_json'])
        value = current.get('search_trace') or {'mode': 'off', 'status': 'off', 'items': []}
        return {**value, 'requests': value.get('requests', [])}

    return {'tools': [artifact.tool(references, restored['sources'])] if artifact else [],
            'journal': journal, 'scope_kind': 'conversation', 'scope_id': state.conversation_id,
            'sources': restored['sources'], 'prompt_reference': prompt, 'restore_trace': trace,
            'binding': {'application_run_id': state.run_id,
                        'provider': snapshot['provider'], 'credential': snapshot['credential'],
                        **({'artifact_source': artifact.reference} if artifact else {})}}
