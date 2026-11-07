"""Bind a discussion attempt to its own frozen prompt, evidence and core session."""
import asyncio
import json
import logging

from .discussion_prompt import build_messages, history_rows
from .generative_ui import add_prompt as generative_prompt
from .knowledge import KnowledgeRun
from .outbound import RunOutbound
from .outbound_review import OutboundReview
from .providers import build_provider, ProviderError
from .search_runtime import SearchToolset, merge_knowledge_reference
from .teaching_runtime import TeachingStream, adopt, public as teaching_public
from .harness_journal import HarnessJournal, HarnessJournalError, digest
from .harness_references import HarnessReferences, PromptReference
from .harness_stream import harness_stream


class DiscussionExecution:
    def __init__(self, service, discussion, turn_id, snapshot, check):
        self.service = service
        self.owner = discussion['owner_id']
        self.scope_id = discussion['id']
        self.run_id = snapshot['attempt_id']
        self.turn_id = turn_id
        self.check = check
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

    def stream(self, provider, messages, sources, toolset, search_run, *, continuing=False, trace_reader=None):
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
        binding = {'discussion_turn':self.turn_id,'attempt':self.run_id,'discussion_contract':1}
        if search_run and search_run.service and toolset and any(tool['name']=='search_web' for tool in toolset.tools):
            binding['search_service'] = {'id':search_run.service['id'],'settings_revision':search_run.settings_revision}
        return harness_stream(provider, messages, executable=runtime.executable, script=runtime.script,
            check=self.check,max_model_steps=runtime.step_budget([],toolset),toolset=toolset,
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


async def continue_discussion(service, identity, discussion_id, turn_id, *, authorized=False):
    """Return the recovered text and teaching outcome without publishing an answer version."""
    if authorized is not True:
        raise HarnessJournalError('explicit_continue_required')
    if service.harness is None:
        raise HarnessJournalError('not_resumable')
    owner = service.learning.principal(identity).owner_id
    discussion = service._owned(owner, discussion_id)
    def owned_turn():
        row = service.db.fetchone("""SELECT t.* FROM learning_discussion_turn t
            JOIN learning_question_discussion d ON d.id=t.discussion_id
            WHERE t.id=? AND d.id=? AND d.owner_id=? AND d.purged_at IS NULL""",(turn_id,discussion_id,owner))
        if row is None or row['status']!='failed' or row['reason']!='interrupted':
            raise HarnessJournalError('not_resumable')
        return row
    turn = owned_turn()
    snapshot = json.loads(turn['provider_snapshot_json'])
    executor = snapshot.get('executor') or {}
    if executor.get('kind') != 'deepseek_core' or executor.get('version') != 1:
        raise HarnessJournalError('not_resumable')
    attempt = snapshot['attempt_id']
    refs = json.loads(turn['sources_json'] or '[]')
    def active():
        current = service.db.fetchone("""SELECT 1 FROM learning_discussion_turn t
            JOIN learning_question_discussion d ON d.id=t.discussion_id
            WHERE t.id=? AND d.id=? AND d.owner_id=? AND d.purged_at IS NULL AND t.status='failed'
              AND t.reason='interrupted' AND json_extract(t.provider_snapshot_json,'$.attempt_id')=?""",
            (turn_id,discussion_id,owner,attempt))
        if current is None:
            raise HarnessJournalError('not_resumable')
        if any(service._resolve(owner,discussion['delegation_id'],ref) is None for ref in refs):
            raise HarnessJournalError('source_unavailable')
        return True

    active()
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
    source = service._source(identity,discussion)
    selection = dict(snapshot.get('source_request') or {'mode':'unspecified','version_ids':[]})
    scope = snapshot.get('source_scope') or {}
    if scope.get('purged'):
        raise HarnessJournalError('source_unavailable')
    if scope.get('conflict_policy'):
        selection['conflict_policy'] = scope['conflict_policy']
    frozen = materials.freeze(identity,'discussion',discussion_id,selection,_read_only=True)
    if frozen is not None:
        frozen['knowledge_references'] = scope.get('knowledge_references',[])
    search_service = getattr(service.chats,'search_service',None)
    search_run = search_service.prepare(owner,snapshot.get('search_request'),config.provider_kind) if search_service else None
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
    if any(m.get('_images') for m in messages):
        raise HarnessJournalError('not_resumable')
    knowledge = None
    def check():
        active()
        if knowledge:
            knowledge.check()
    execution = DiscussionExecution(service,discussion,turn_id,snapshot,check)
    if frozen and frozen.get('knowledge_base'):
        knowledge = KnowledgeRun(materials,identity,'discussion',discussion_id,frozen,active=active,
                                 register=execution.continued_knowledge)
    async with asyncio.timeout(config.timeout_seconds) as deadline:
        toolset = None
        if knowledge or (search_run and search_run.selection['mode']=='external'):
            # A prior runtime's leases or outbound approvals cannot authorize a new send.
            outbound = RunOutbound(service.outbound,owner=owner,kind='discussion',scope_id=discussion_id,run_id=attempt,
                                   active=active,public_query=None,timeout=deadline,messages=messages)
            outbound.reviewer = OutboundReview(config,transport=service.verification.transport,
                diagnostics=getattr(service.chats,'diagnostics',None),owner=owner,kind='discussion',check=check)
            toolset = SearchToolset(search_service,search_run,messages,execution.continued_trace,outbound=outbound,
                knowledge=knowledge,strict_only=bool(frozen and frozen['mode']=='only' and knowledge),
                policy_time=executor['policy_time'],policy_public_query=executor['policy_query'])
        stream = execution.stream(provider,messages,source_refs(discussion,snapshot,history,refs),toolset,search_run,continuing=True)
        record = snapshot.get('teaching')
        decoder = TeachingStream(record) if record else None
        parts = []
        chunks = decoder.filter(stream) if decoder else stream
        async for chunk in chunks:
            if chunk.kind=='content':
                parts.append(chunk.text)
    check()
    reply = ''.join(parts)
    if not reply.strip():
        raise ProviderError('未取得完整的讨论回答。','empty_response')
    if decoder:
        completed = service.db.fetchone("SELECT updated_at FROM learning_harness_run WHERE owner_id=? AND id=? AND state='succeeded'",
                                        (owner,attempt))
        if completed is None:
            raise HarnessJournalError('not_resumable')
        adopt(record,decoder.proposal(),body=reply,user_text=turn['user_content'],at=completed[0],
              not_applied_reason=decoder.not_applied_reason,reply_start=decoder.reply_start)
    return reply, teaching_public(snapshot,'succeeded')
