"""Bind a discussion attempt to its own frozen prompt, evidence and core session."""
import asyncio
from copy import deepcopy
import json
import logging
from uuid import uuid4

from .model_extras import attach_discussion_tools, visible_hosted_chunks
from .discussion_prompt import build_messages, history_rows
from .generative_ui import add_prompt as generative_prompt
from .knowledge import KnowledgeRun
from .material_images import check_image_sources
from .outbound import RunOutbound
from .providers import build_provider, ProviderError
from .search_runtime import SearchToolset, merge_knowledge_reference
from .teaching_runtime import TeachingStream, adopt, remap as remap_teaching
from .harness_journal import HarnessJournal, HarnessJournalError, digest
from .harness_references import HarnessReferences, PromptReference
from .harness_stream import harness_stream
from .core.learning import utc_timestamp


class DiscussionExecution:
    def __init__(self, service, discussion, turn_id, snapshot, check):
        self.service = service
        self.owner = discussion['owner_id']
        self.scope_id = discussion['id']
        self.run_id = snapshot['attempt_id']
        self.turn_id = turn_id
        self.check = check
        self.client_tools = snapshot['executor'].get('client_tools', [])
        self.contract = snapshot['executor']['version']
        self.references = HarnessReferences({}, check=check)
        self.journal = HarnessJournal(service.db, service.chats.materials.workspace_gate, owner=self.owner,
            run_id=self.run_id, check=check, bodies_authorized=True, references=self.references)
        self.scope = snapshot.get('source_scope') or {}
        trace = snapshot.get('search_trace') or {'mode':'off','status':'off','items':[]}
        self.trace = {**trace, 'requests':trace.get('requests',[])}
        self.urls = {item['url'] for item in self.trace['items']}

    def restore_local_evidence(self):
        """Only continued work uses local evidence; the visible interrupted turn stays fixed."""
        saved = []
        for effect in self.journal.effects():
            if effect['state'] != 'applied':
                continue
            if effect['tool_name'] == 'discussion_page':
                self.urls.add(json.loads(effect['result_json']))
            elif effect['tool_name'] == 'discussion_knowledge':
                saved.append(json.loads(effect['result_json']))
        for ref in sorted(saved, key=lambda ref:int(ref['marker'].removeprefix('【资料').removesuffix('】'))):
            self.scope = merge_knowledge_reference(self.scope,
                {'id':ref['version_id'],'material_id':ref['material_id']}, ref)
        existing = {item['url'] for item in self.trace['items']}
        self.trace['items'] = [*self.trace['items'], *({'url':url} for url in sorted(self.urls-existing))]

    def continued_trace(self, trace):
        # Preserve page-read eligibility across a second interruption. The model's
        # original tool results are already in the protocol journal.
        if self.journal.epoch is None:
            return  # Tool construction and checkpoint restore do not acquire new evidence.
        for item in trace['items']:
            url = item['url']
            if url not in self.urls:
                self.journal.apply_transactional('discussion-page:'+digest(url),'discussion_page',
                    {'url':url},lambda *_:url)
                self.urls.add(url)
        self.trace = trace

    def continued_knowledge(self, version, reference):
        self.scope = merge_knowledge_reference(self.scope,version,reference)
        saved = next(ref for ref in self.scope['knowledge_references'] if all(ref[k]==v for k,v in reference.items()))
        self.references.include_sources([{'kind':'material','id':version['material_id']}])
        self.journal.apply_transactional('discussion-knowledge:'+digest(saved),'discussion_knowledge',
            {'hash':digest(saved)},lambda *_:saved)
        return self.scope

    def stream(self, provider, messages, sources, toolset, search_run, *, continuing=False, trace_reader=None, waiting):
        runtime = self.service.harness
        initial = toolset.messages if toolset else messages
        prompt = PromptReference(self.run_id,provider,lambda:initial,check=self.check,sources=sources)
        self.references.resolvers['run_prompt'] = prompt.resolve
        if toolset and toolset.knowledge:
            self.references.resolvers['knowledge_result'] = toolset.knowledge.resolve_result_reference
        if continuing:
            self.restore_local_evidence()
            if toolset and toolset.knowledge:
                toolset.knowledge.restore_registered_references(self.scope)
        binding = {'discussion_turn':self.turn_id,'attempt':self.run_id,'discussion_contract':self.contract}
        tools = []
        if self.contract >= 2 and self.scope.get('mode') != 'only':
            from .harness_image import image_tool
            tools.append(image_tool(self.service.chats, self.owner, 'discussion', self.scope_id,
                                    self.journal, provider._transport))
        if self.contract >= 3:
            from .harness_study_tools import room_tools
            tools.extend(room_tools(self.service.chats, self.owner, 'discussion', self.scope_id, self.journal,
                                    source_only=self.scope.get('mode') == 'only', client_tools=self.client_tools,
                                    waiting=waiting))
        if search_run and search_run.service and toolset and any(tool['name']=='search_web' for tool in toolset.tools):
            binding['search_service'] = {'id':search_run.service['id'],'settings_revision':search_run.settings_revision}
        return harness_stream(provider, messages, executable=runtime.executable, script=runtime.script,
            check=self.check,max_model_steps=runtime.step_budget(tools,toolset),tools=tools,toolset=toolset,
            journal=self.journal,scope_kind='discussion',scope_id=self.scope_id,sources=sources,
            binding=binding,prompt_reference=prompt,restore_trace=trace_reader or (lambda:self.trace),
            result_window=bool(toolset),pressure_only=True,whole_steps=bool(toolset),scoped_receipts=True,
            search_tool_version='3',continue_authorized=continuing,read_completed=continuing)


def source_refs(discussion, snapshot, history, refs):
    sources = {('discussion',discussion['id']),('verification',discussion['verification_id']),
               ('submission',discussion['submission_id'])}
    for ref in refs:
        if ref['kind']=='teaching':
            sources.add(('conversation',ref['conversation_id']))
        else:
            sources.add(('discussion',ref['discussion_id']))
    for snap in [snapshot, *(json.loads(row['provider_snapshot_json']) for row in history if row)]:
        scope = snap.get('source_scope') or {}
        sources.update(('material',item) for item in scope.get('material_ids',[]))
    if (snapshot.get('source_scope') or {}).get('knowledge_base'):
        sources.add(('knowledge_scope','discussion:'+discussion['id']))
    return [{'kind':kind,'id':identifier} for kind,identifier in sorted(sources)]


def finish_journal(journal, status, reason):
    try:
        if status=='succeeded':
            journal.retire_content()
        elif status=='failed' and reason!='interrupted':
            journal.reject_publication(canceled=reason=='cancelled')
    except Exception:
        logging.getLogger('nautilus.harness').warning('Discussion journal cleanup deferred for attempt %s', journal.run_id)


async def _continued_output(stream, decoder, provider):
    from .generation_trace import GenerationRecorder
    recorder = GenerationRecorder(lambda _: None)
    provider.hosted_image_event = recorder.observe
    chunks = decoder.filter(stream) if decoder else stream
    text, reasoning, model_turn = [], [], None
    async for chunk in visible_hosted_chunks(provider, chunks):
        recorder.observe(chunk)
        if chunk.kind == 'content':
            text.append(chunk.text)
        elif chunk.kind == 'reasoning':
            reasoning.append(chunk.text)
        elif chunk.kind == 'model_turn':
            model_turn = json.loads(chunk.text)
    result = {'reply': ''.join(text), 'reasoning': ''.join(reasoning), 'model_turn': model_turn}
    recorder.finish('succeeded')
    result['generation_trace'] = recorder.trace
    return result


async def _continue_prepared_discussion(service, identity, discussion, turn, snapshot):
    """Start the first durable answer only after revalidating a saved preparation."""
    from .learning_domain import DomainError
    from .source_runtime import public_scope

    owner, discussion_id, turn_id = discussion['owner_id'], discussion['id'], turn['id']
    attempt = snapshot.get('attempt_id')
    prep = snapshot.get('preparation') or {}
    if (not attempt or prep.get('version') != 1 or not prep.get('response_ready')
            or not snapshot.get('source_digest') or service.harness is None):
        raise HarnessJournalError('not_resumable')
    executor = snapshot.get('executor') or {}
    if executor.get('kind') != 'deepseek_core' or executor.get('version') not in (1, 2, 3):
        raise HarnessJournalError('not_resumable')

    from .harness_journal import digest

    def active():
        current = service.db.fetchone("""SELECT t.provider_snapshot_json,t.status,t.reason,d.purged_at,
                v.purged_at AS verification_purged,s.purged_at AS submission_purged
            FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id
            JOIN learning_verification v ON v.owner_id=d.owner_id AND v.id=d.verification_id
            LEFT JOIN learning_verification_submission s ON s.owner_id=d.owner_id AND s.id=d.submission_id
            WHERE t.id=? AND d.id=? AND d.owner_id=?""", (turn_id, discussion_id, owner))
        if (current is None or current['status'] != 'failed' or current['reason'] != 'interrupted'
                or current['purged_at'] is not None or current['verification_purged'] is not None
                or current['submission_purged'] is not None):
            raise HarnessJournalError('not_resumable')
        current_snapshot = json.loads(current['provider_snapshot_json'] or '{}')
        if current_snapshot.get('attempt_id') != attempt or not (current_snapshot.get('preparation') or {}).get('response_ready'):
            raise HarnessJournalError('not_resumable')
        state_revision = snapshot.get('current_state_revision')
        if state_revision is not None:
            state = service.db.fetchone('''SELECT revision,source_scope_json FROM learning_conversation_current_state
                WHERE owner_id=? AND kind='discussion' AND scope_id=?''', (owner, discussion_id))
            if (state is None or state['revision'] != state_revision
                    or json.loads(state['source_scope_json']) != snapshot.get('source_request', {'mode':'unspecified','version_ids':[]})):
                raise HarnessJournalError('source_scope_changed')
        refs = json.loads(turn['sources_json'] or '[]')
        if any(service._resolve(owner, discussion['delegation_id'], ref) is None for ref in refs):
            raise HarnessJournalError('source_unavailable')
        materials = service.chats.materials
        selection = dict(snapshot.get('source_request') or {'mode':'unspecified','version_ids':[]})
        saved_scope = snapshot.get('source_scope') or {}
        if saved_scope.get('conflict_policy'):
            selection['conflict_policy'] = saved_scope['conflict_policy']
        try:
            current_scope = materials.freeze(identity, 'discussion', discussion_id, selection, _read_only=True) if materials else None
        except DomainError as error:
            raise HarnessJournalError('source_unavailable') from error
        if current_scope is not None and public_scope(current_scope) != saved_scope:
            raise HarnessJournalError('source_unavailable')
        return True

    active()
    try:
        source = service._source(identity, discussion)
    except DomainError as error:
        raise HarnessJournalError('source_unavailable') from error
    if digest(source) != snapshot['source_digest']:
        raise HarnessJournalError('source_unavailable')
    if service.model_control is None:
        profile, config = service.verification._runtime(owner, discussion['session_id'])
    else:
        profile, config, model = service.model_control.runtime(owner, 'discussion', discussion_id,
            snapshot.get('model_override'), None)
        if snapshot.get('provider_model_id') != model['model']['id']:
            raise HarnessJournalError('configuration_changed')
    expected = {'model':config.model, 'provider_kind':config.provider_kind, 'base_url':config.base_url,
                'timeout_seconds':config.timeout_seconds, 'provider_profile_id':profile.get('id'),
                'provider_config_version':profile.get('config_version')}
    if any(snapshot.get(key) != value for key, value in expected.items()):
        raise HarnessJournalError('configuration_changed')

    provider = build_provider(config, transport=service.verification.transport)
    materials = service.chats.materials
    selection = dict(snapshot.get('source_request') or {'mode':'unspecified','version_ids':[]})
    scope = snapshot.get('source_scope') or {}
    if scope.get('purged'):
        raise HarnessJournalError('source_unavailable')
    if scope.get('conflict_policy'):
        selection['conflict_policy'] = scope['conflict_policy']
    try:
        frozen = materials.freeze(identity, 'discussion', discussion_id, selection, _read_only=True) if materials else None
    except DomainError as error:
        raise HarnessJournalError('source_unavailable') from error
    if frozen and public_scope(frozen) != scope:
        raise HarnessJournalError('source_unavailable')
    if frozen is not None:
        frozen['knowledge_references'] = scope.get('knowledge_references', [])

    search_service = getattr(service.chats, 'search_service', None)
    try:
        search_run = search_service.prepare(owner, snapshot.get('search_request'), config) if search_service else None
    except (DomainError, ProviderError) as error:
        raise HarnessJournalError('configuration_changed') from error
    refs = json.loads(turn['sources_json'] or '[]')
    hits = []
    for ref in refs:
        resolved = service._resolve(owner, discussion['delegation_id'], ref)
        if resolved is None:
            raise HarnessJournalError('source_unavailable')
        hits.append({**ref, **resolved})
    history = history_rows(service, discussion_id, snapshot)
    history_ids = snapshot.get('reply', {}).get('history_turn_ids', [])
    if len(history) != len(history_ids) or any(row is None for row in history):
        raise HarnessJournalError('source_unavailable')
    messages = await build_messages(service, identity, discussion_id, snapshot, source, hits, history,
        turn['user_content'], frozen, search_run, active)
    presentation = snapshot.get('presentation') or {'mode':'model','revision':0}
    if not (prep.get('presentation_decision_completed') and prep.get('history_selection_completed')
            and prep.get('sources_registered')):
        raise HarnessJournalError('not_resumable')
    messages = generative_prompt(messages, presentation, presentation.get('decision'), snapshot.get('interactive_attempt'))

    knowledge = None
    execution = None
    def check():
        active()
        check_image_sources(materials, identity, 'discussion', discussion_id, frozen)
        if knowledge:
            knowledge.check()
    execution = DiscussionExecution(service, discussion, turn_id, snapshot, check)
    if frozen and frozen.get('knowledge_base'):
        knowledge = KnowledgeRun(materials, identity, 'discussion', discussion_id, frozen,
            active=active, register=execution.continued_knowledge)
    external = knowledge or (search_run is not None and search_run.selection['mode'] == 'external')
    outbound = RunOutbound(service.outbound, owner=owner, kind='discussion', scope_id=discussion_id,
        run_id=attempt, active=active)
    toolset = None
    if external:
        executor = snapshot.get('executor') or {}
        toolset = SearchToolset(search_service, search_run, messages, execution.continued_trace,
            outbound=outbound, knowledge=knowledge, strict_only=bool(frozen and frozen['mode'] == 'only' and knowledge),
            policy_time=executor.get('policy_time'), policy_public_query=executor.get('policy_query'))

    record = snapshot.get('teaching')
    decoder = TeachingStream(record) if record else None
    async with asyncio.timeout(config.timeout_seconds) as deadline:
        outbound.timeout = deadline
        stream = execution.stream(provider, messages, source_refs(discussion, snapshot, history, refs),
            toolset, search_run, continuing=False, waiting=outbound.waiting)
        attach_discussion_tools(provider, service.chats, owner, discussion_id, snapshot, frozen, check, messages, decoder)
        output = await _continued_output(stream, decoder, provider)
    check()
    reply = output['reply']
    if not reply.strip():
        raise ProviderError('未取得完整的讨论回答。', 'empty_response')
    completed = service.db.fetchone("SELECT updated_at FROM learning_harness_run WHERE owner_id=? AND id=? AND state='succeeded'",
        (owner, attempt))
    if completed is None:
        raise HarnessJournalError('not_resumable')
    return {**output,
        'proposal': decoder.proposal() if decoder else None,
        'reply_start': decoder.reply_start if decoder else 0,
        'not_applied_reason': decoder.not_applied_reason if decoder else None,
        'finished_at': completed['updated_at'], 'snapshot': snapshot,
        'source_scope': execution.scope, 'search_trace': execution.trace}


def reconcile_discussion_outputs(service):
    """The turn owns publication. Reopening can complete cleanup but never dispatch a model."""
    rows = service.db.fetchall("""SELECT h.owner_id,h.id,t.status,t.reason FROM learning_harness_run h
        JOIN learning_discussion_turn t ON t.discussion_id=h.scope_id
          AND json_extract(t.provider_snapshot_json,'$.attempt_id')=h.id
        JOIN learning_question_discussion d ON d.id=t.discussion_id AND d.owner_id=h.owner_id
        WHERE h.scope_kind='discussion' AND (
            (h.state='succeeded' AND h.header_json IS NOT NULL
             AND (t.status='succeeded' OR (t.status='failed' AND COALESCE(t.reason,'')<>'interrupted')))
            OR (h.state IN ('queued','failed','interrupted') AND t.status='failed' AND t.reason='cancelled'))""")
    for row in rows:
        journal = HarnessJournal(service.db,service.chats.materials.workspace_gate,owner=row['owner_id'],run_id=row['id'],
                                 check=lambda:None,bodies_authorized=True)
        finish_journal(journal,row['status'],row['reason'])


def continuation_request_key(turn_id):
    return f'continue:{turn_id}'


def _publish_continued_version(service, identity, discussion, turn, continuation):
    """Publish a completed continuation as a sibling answer version, preserving the interrupted turn."""
    owner, discussion_id, source_turn_id = discussion['owner_id'], discussion['id'], turn['id']
    request_key = continuation_request_key(source_turn_id)
    existing = service.db.fetchone('SELECT id FROM learning_discussion_turn WHERE discussion_id=? AND request_key=?',
        (discussion_id, request_key))
    if existing:
        return service.get(identity, discussion_id)

    new_id = str(uuid4())
    snapshot = deepcopy(continuation['snapshot'])
    reply = snapshot.get('reply') or {}
    reply['retry_of'] = source_turn_id
    reply['requested_parent'] = reply.get('parent_turn_id')
    reply['edit_of'] = None
    snapshot['reply'] = reply
    snapshot['source_scope'] = continuation['source_scope']
    snapshot['search_trace'] = continuation['search_trace']
    if continuation['model_turn'] is not None:
        snapshot['model_turn'] = continuation['model_turn']
    snapshot.pop('generation_trace', None)
    if continuation.get('generation_trace'):
        snapshot['generation_trace'] = continuation['generation_trace']

    history_ids = reply.get('history_turn_ids', [])
    remap_ids = {identifier: identifier for identifier in history_ids}
    if reply.get('parent_turn_id'):
        remap_ids[reply['parent_turn_id']] = reply['parent_turn_id']
    remap_ids[source_turn_id] = new_id
    remap_teaching(snapshot, remap_ids)
    if snapshot.get('teaching') is not None:
        adopt(snapshot['teaching'], continuation['proposal'], body=continuation['reply'],
            user_text=turn['user_content'], at=continuation['finished_at'],
            not_applied_reason=continuation['not_applied_reason'], reply_start=continuation['reply_start'])

    created_at = utc_timestamp()
    published = False
    with service.db.transaction(immediate=True) as c:
        current = c.execute('''SELECT t.status,t.reason,t.provider_snapshot_json,d.purged_at,v.purged_at AS verification_purged,
                s.purged_at AS submission_purged
            FROM learning_discussion_turn t JOIN learning_question_discussion d ON d.id=t.discussion_id
            JOIN learning_verification v ON v.owner_id=d.owner_id AND v.id=d.verification_id
            LEFT JOIN learning_verification_submission s ON s.owner_id=d.owner_id AND s.id=d.submission_id
            WHERE t.id=? AND d.id=? AND d.owner_id=?''', (source_turn_id, discussion_id, owner)).fetchone()
        if (current is None or current['status'] != 'failed' or current['reason'] != 'interrupted'
                or current['purged_at'] is not None or current['verification_purged'] is not None
                or current['submission_purged'] is not None):
            raise HarnessJournalError('not_resumable')
        existing = c.execute('SELECT id FROM learning_discussion_turn WHERE discussion_id=? AND request_key=?',
            (discussion_id, request_key)).fetchone()
        if not existing:
            c.execute('''INSERT INTO learning_discussion_turn
                (id,discussion_id,request_key,user_content,assistant_content,reasoning_content,status,reason,
                 sources_json,provider_snapshot_json,created_at,finished_at)
                VALUES (?,?,?,?,?,?,'succeeded',NULL,?,?,?,?)''',
                (new_id, discussion_id, request_key, turn['user_content'], continuation['reply'],
                 continuation['reasoning'] or None, turn['sources_json'], json.dumps(snapshot, ensure_ascii=False),
                 created_at, continuation['finished_at']))
            if service.current_state is not None:
                service.current_state.advance(owner, 'discussion', discussion_id, new_id, c)
            published = True

    if not published:
        return service.get(identity, discussion_id)

    journal = HarnessJournal(service.db, service.chats.materials.workspace_gate, owner=owner,
        run_id=snapshot['attempt_id'], check=lambda: None, bodies_authorized=True)
    finish_journal(journal, 'succeeded', None)
    if service.suggestions:
        service.suggestions.schedule(owner, 'discussion', discussion_id, new_id)
    return service.get(identity, discussion_id)


async def continue_discussion(service, identity, discussion_id, turn_id, *, authorized=False):
    """Resume an explicit interrupted run and publish its result as a new answer version."""
    if authorized is not True:
        raise HarnessJournalError('explicit_continue_required')
    if service.harness is None:
        raise HarnessJournalError('not_resumable')
    owner = service.learning.principal(identity).owner_id
    discussion = service._owned(owner, discussion_id)
    request_key = continuation_request_key(turn_id)
    existing = service.db.fetchone('SELECT id FROM learning_discussion_turn WHERE discussion_id=? AND request_key=?',
        (discussion_id, request_key))
    if existing:
        return service.get(identity, discussion_id)
    def owned_turn():
        row = service.db.fetchone("""SELECT t.* FROM learning_discussion_turn t
            JOIN learning_question_discussion d ON d.id=t.discussion_id
            WHERE t.id=? AND d.id=? AND d.owner_id=? AND d.purged_at IS NULL""",(turn_id,discussion_id,owner))
        if row is None or row['status']!='failed' or row['reason']!='interrupted':
            raise HarnessJournalError('not_resumable')
        return row
    turn = owned_turn()
    snapshot = json.loads(turn['provider_snapshot_json'])
    if (snapshot.get('search_request') or {}).get('mode') == 'native':
        raise HarnessJournalError('not_resumable')
    attempt = snapshot.get('attempt_id')
    preparation = snapshot.get('preparation') or {}
    existing_run = service.db.fetchone('SELECT state FROM learning_harness_run WHERE owner_id=? AND id=?', (owner, attempt)) if attempt else None
    if preparation.get('response_ready') and existing_run is None:
        continuation = await _continue_prepared_discussion(service, identity, discussion, turn, snapshot)
        return _publish_continued_version(service, identity, discussion, turn, continuation)
    executor = snapshot.get('executor') or {}
    if executor.get('kind') != 'deepseek_core' or executor.get('version') not in (1, 2, 3):
        raise HarnessJournalError('not_resumable')
    from .learning_domain import DomainError
    from .source_runtime import public_scope
    attempt = snapshot['attempt_id']
    if not snapshot.get('source_digest'):
        raise HarnessJournalError('not_resumable')
    refs = json.loads(turn['sources_json'] or '[]')
    def active():
        current = service.db.fetchone("""SELECT 1 FROM learning_discussion_turn t
            JOIN learning_question_discussion d ON d.id=t.discussion_id
            WHERE t.id=? AND d.id=? AND d.owner_id=? AND d.purged_at IS NULL AND t.status='failed'
              AND t.reason='interrupted' AND json_extract(t.provider_snapshot_json,'$.attempt_id')=?""",
            (turn_id,discussion_id,owner,attempt))
        if current is None:
            raise HarnessJournalError('not_resumable')
        state_revision = snapshot.get('current_state_revision')
        if state_revision is not None:
            state = service.db.fetchone('''SELECT revision,source_scope_json FROM learning_conversation_current_state
                WHERE owner_id=? AND kind='discussion' AND scope_id=?''', (owner, discussion_id))
            if (state is None or state['revision'] != state_revision
                    or json.loads(state['source_scope_json']) != snapshot.get('source_request', {'mode':'unspecified','version_ids':[]})):
                raise HarnessJournalError('source_scope_changed')
        if any(service._resolve(owner,discussion['delegation_id'],ref) is None for ref in refs):
            raise HarnessJournalError('source_unavailable')
        return True

    active()
    try:
        source = service._source(identity, discussion)
    except DomainError as error:
        raise HarnessJournalError('source_unavailable') from error
    if digest(source) != snapshot['source_digest']:
        raise HarnessJournalError('source_unavailable')
    if service.model_control is None:
        profile, config = service.verification._runtime(owner,discussion['session_id'])
    else:
        profile,config,model = service.model_control.runtime(owner,'discussion',discussion_id,snapshot.get('model_override'),None)
        if snapshot.get('provider_model_id') != model['model']['id']:
            raise HarnessJournalError('configuration_changed')
    expected = {'model':config.model,'provider_kind':config.provider_kind,'base_url':config.base_url,
                'timeout_seconds':config.timeout_seconds,'provider_profile_id':profile.get('id'),
                'provider_config_version':profile.get('config_version')}
    if any(snapshot.get(key) != value for key,value in expected.items()):
        raise HarnessJournalError('configuration_changed')
    provider = build_provider(config,transport=service.verification.transport)
    materials = service.chats.materials
    selection = dict(snapshot.get('source_request') or {'mode':'unspecified','version_ids':[]})
    scope = snapshot.get('source_scope') or {}
    if scope.get('purged'):
        raise HarnessJournalError('source_unavailable')
    if scope.get('conflict_policy'):
        selection['conflict_policy'] = scope['conflict_policy']
    try:
        frozen = materials.freeze(identity,'discussion',discussion_id,selection,_read_only=True)
    except DomainError as error:
        raise HarnessJournalError('source_unavailable') from error
    if frozen is not None:
        if 'knowledge_references' in scope:
            frozen['knowledge_references'] = scope['knowledge_references']
        current_scope = public_scope(frozen)
        expected_scope = deepcopy(scope)
        selected_ids = expected_scope.get('selection_version_ids', expected_scope.get('version_ids', []))
        if expected_scope.get('knowledge_references'):
            expected_scope['version_ids'] = list(selected_ids)
            expected_scope['materials'] = [item for item in expected_scope.get('materials', [])
                                           if item.get('id') in selected_ids]
            expected_scope['material_ids'] = list(dict.fromkeys(
                item['material_id'] for item in expected_scope['materials']))
            expected_scope.pop('knowledge_references', None)
            current_scope.pop('knowledge_references', None)
        if current_scope != expected_scope:
            raise HarnessJournalError('source_unavailable')
    search_service = getattr(service.chats,'search_service',None)
    search_run = search_service.prepare(owner,snapshot.get('search_request'),config) if search_service else None
    hits = []
    for ref in refs:
        source_row = service._resolve(owner, discussion['delegation_id'], ref)
        if source_row is None:
            raise HarnessJournalError('source_unavailable')
        hits.append({**ref, **source_row})
    history = history_rows(service,discussion_id,snapshot)
    messages = await build_messages(service,identity,discussion_id,snapshot,source,hits,history,turn['user_content'],
                                    frozen,search_run,active)
    presentation = snapshot.get('presentation') or {'mode':'model','revision':0}
    messages = generative_prompt(messages,presentation,presentation.get('decision'),snapshot.get('interactive_attempt'))
    knowledge = None
    def check():
        active()
        check_image_sources(materials, identity, 'discussion', discussion_id, frozen)
        if knowledge:
            knowledge.check()
    execution = DiscussionExecution(service,discussion,turn_id,snapshot,check)
    if frozen and frozen.get('knowledge_base'):
        knowledge = KnowledgeRun(materials,identity,'discussion',discussion_id,frozen,active=active,
                                 register=execution.continued_knowledge)
    async with asyncio.timeout(config.timeout_seconds) as deadline:
        toolset = None
        # A prior runtime's leases or outbound approvals cannot authorize a new send.
        outbound = RunOutbound(service.outbound,owner=owner,kind='discussion',scope_id=discussion_id,run_id=attempt,
                               active=active,timeout=deadline)
        if knowledge or (search_run and search_run.selection['mode']=='external'):
            toolset = SearchToolset(search_service,search_run,messages,execution.continued_trace,outbound=outbound,
                knowledge=knowledge,strict_only=bool(frozen and frozen['mode']=='only' and knowledge),
                policy_time=executor['policy_time'],policy_public_query=executor['policy_query'])
        stream = execution.stream(provider,messages,source_refs(discussion,snapshot,history,refs),toolset,search_run,
                                  continuing=True,waiting=outbound.waiting)
        record = snapshot.get('teaching')
        decoder = TeachingStream(record) if record else None
        attach_discussion_tools(provider, service.chats, owner, discussion_id, snapshot, frozen, check, messages, decoder)
        output = await _continued_output(stream, decoder, provider)
    check()
    reply = output['reply']
    if not reply.strip():
        raise ProviderError('未取得完整的讨论回答。','empty_response')
    completed = service.db.fetchone("SELECT updated_at FROM learning_harness_run WHERE owner_id=? AND id=? AND state='succeeded'",
                                    (owner,attempt))
    if completed is None:
        raise HarnessJournalError('not_resumable')
    continuation = {**output,
        'proposal':decoder.proposal() if decoder else None,
        'reply_start':decoder.reply_start if decoder else 0,
        'not_applied_reason':decoder.not_applied_reason if decoder else None,
        'finished_at':completed['updated_at'],'snapshot':snapshot,
        'source_scope':execution.scope,'search_trace':execution.trace}
    return _publish_continued_version(service, identity, discussion, turn, continuation)
