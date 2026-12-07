"""Project previously verified tool output into smaller provider requests.

Full messages stay in the run's native history. Only the outgoing copy changes.
The saved index contains wire positions and fingerprints, not another copy of
knowledge, prompt text, reasoning or tool bodies.
"""
from __future__ import annotations

import copy
import json
import re

from .harness_journal import digest, HarnessJournalError
from .harness_steps import StepArchive
from .harness_search import WEB_TOOLS


WINDOW_BYTES = 32 * 1024
MIN_RESULT_BYTES = 2048
RECALL = 'harness_recall'

# Carry exact, distinctive terms across adjacent evidence reads. Both the
# recent text and matching excerpts already belong to this run's active scope.
TOKEN = re.compile(r"[^\W_]+(?:[._/-][^\W_]+)*")
KNOWLEDGE = {'search_knowledge_base','read_knowledge_note'}


def json_object(content):
    try:
        parsed = json.loads(content)
    except (ValueError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def source_items(parsed):
    items = parsed.get('items', [parsed])
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict) and isinstance(item.get('text'), str)]


def linked_excerpts(items, terms):
    if not terms:
        return []
    found = {}
    for item in items:
        text = item['text']
        for token in TOKEN.finditer(text):
            word = token.group()
            if word not in terms:
                continue
            # Repeated terms don't identify a single evidentiary passage.
            found[word] = None if word in found else {
                'marker':item.get('marker'),'term':word,
                'excerpt':text[max(0,token.start()-80):token.end()+96]}
    return [found[word] for word in terms if found.get(word)][:4]


def shorten_result(content, entry, step, terms):
    parsed = json_object(content)
    summary = {'tool': entry['name'], 'preview': content[:320]}
    for key in ('digest', 'parent_digest', 'candidate_digest', 'receipt', 'contract', 'passed', 'failed_step', 'answer_id'):
        value = parsed.get(key)
        if type(value) is bool or isinstance(value, str) and len(value) <= 160:
            summary[key] = value
    items = source_items(parsed) if entry['name'] in KNOWLEDGE else []
    if items:
        fields = ('marker', 'title', 'version_id', 'start_line', 'end_line')
        summary['sources'] = [{key: item[key] for key in fields if key in item} for item in items]
        excerpts = linked_excerpts(items, terms)
        if excerpts:
            summary['linked_excerpts'] = excerpts
    summary['lookup'] = '查本结果中的记录时用 harness_recall，match 填编号或原文词；无需再次搜索或读取整份资料。'
    summary['read_full_result'] = {'tool': RECALL, 'step': step, 'call_id': entry['id']}
    return json.dumps(summary, ensure_ascii=False, separators=(',', ':'))


class ResultWindow:
    def __init__(self, threshold, references=None, *, pressure_only=False, context_tokens=None, whole_steps=False,
                 search_sources=False, pressure_policy=None):
        self.threshold = threshold
        self.references = references
        self.pressure_only = pressure_only
        self.context_tokens = context_tokens if type(context_tokens) is int and context_tokens > 0 else None
        self.pressure_policy = pressure_policy or {'version': 1, 'context_tokens': self.context_tokens}
        self.limit_tokens = (pressure_policy.get('limit_tokens') if pressure_policy is not None
                             else self.context_tokens * 0.8 if self.context_tokens else None)
        self.groups = []
        self.released = set()
        self.archive = StepArchive(references, MIN_RESULT_BYTES) if whole_steps else None
        self.search_slots = {} if search_sources else None
        self.projected_requests = 0
        self.content_bytes_saved = 0

    def snapshot(self):
        return {'groups':self.groups, 'released':[list(pair) for pair in sorted(self.released)],
                'projected_requests':self.projected_requests,'content_bytes_saved':self.content_bytes_saved,
                **({'steps':self.archive.snapshot()} if self.archive else {}),
                **({'search_slots':self.search_slots} if self.search_slots is not None else {})}

    def restore(self, state):
        self.groups = state['groups']
        self.released = {tuple(item) for item in state['released']}
        self.projected_requests = state['projected_requests']
        self.content_bytes_saved = state['content_bytes_saved']
        if self.archive:
            self.archive.restore(state['steps'])
        if self.search_slots is not None:
            self.search_slots = state['search_slots']

    @property
    def has_recall(self):
        return bool(self.released or self.archive and self.archive.released)

    def admit(self, step, proof, turn, results, outcomes, end, *, session=None, start=None):
        # The native turn already matched Python's exact per-ID outcomes. Also
        # require the upstream session's balanced span and the identical call set.
        if proof is None:
            return
        ids = [call.id for call in turn.calls]
        if (proof.get('step') != step or proof.get('calls') != ids
                or sorted(proof.get('results', [])) != sorted(ids)):
            raise HarnessJournalError('compaction_group_mismatch')
        self.index_search_results(step,turn,results,outcomes,end)
        entries = []
        for index,(call,result) in enumerate(zip(turn.calls,results,strict=True)):
            content = result['content']
            outcome = outcomes.get(call.id)
            if not outcome or outcome['is_error'] or outcome['content'] != content:
                return  # Keep failed, unknown and interrupted groups verbatim.
            size = len(content.encode())
            if call.name != RECALL and size >= MIN_RESULT_BYTES:
                entries.append({'id':call.id,'name':call.name,'index':index,'bytes':size,'hash':digest(content)})
        # Small groups also mark the latest completed step, which stays verbatim.
        evidence = [{'id':call.id,'name':call.name,'index':i} for i,call in enumerate(turn.calls)
                    if call.name in KNOWLEDGE and 0 < len(results[i]['content']) <= 8192]
        self.groups.append({'step':step,'end':end,'count':len(ids),'entries':entries,'evidence':evidence})
        if self.archive:
            self.archive.admit(session, step, start, turn)

    def index_search_results(self, step, turn, results, outcomes, end):
        if self.search_slots is not None:
            # One failed sibling prevents compaction of the group, but does not
            # invalidate another sibling's successful, individually verified result.
            for index,(call,result) in enumerate(zip(turn.calls,results,strict=True)):
                outcome = outcomes.get(call.id)
                if (call.name in WEB_TOOLS and outcome and not outcome['is_error']
                        and outcome['content'] == result['content'] and result['call_id'] == call.id):
                    self.search_slots[f'{step}:{index+1}'] = {'id':call.id,'name':call.name,'index':index,
                        'count':len(turn.calls),'end':end,'hash':digest(result['content'])}

    def project(self, session, usage=(), *, overflow=False, resume_state=None):
        if self.pressure_only and not overflow and not self.has_recall:
            recent = usage[-1] if usage and usage[-1] else {}
            occupied = recent.get('prompt_tokens', 0) + recent.get('output_tokens', 0)
            if self.limit_tokens is None or occupied < self.limit_tokens:
                return None
        if self.archive:
            self.archive.index_prior(session)
        elif len(self.groups) < 2:
            return None
        old_groups = {g['step']:g for g in self.groups[:-1]}
        candidates = {step:entry for step, entry in self.archive.entries.items()
                      if not entry['calls'] or step in old_groups} if self.archive else {}
        if not overflow and not self.has_recall:
            source_bytes = sum(e['bytes'] for g in self.groups for e in g['entries'])
            if source_bytes + sum(e['bytes'] for e in candidates.values()) < self.threshold:
                return None
        projected = session.request_history.copy()
        saved = 0
        recent = self.groups[-1] if self.groups else None
        terms = {}
        for slot in recent['evidence'] if recent else ():
            value = self._slot(session.kind,session.request_history,recent,slot)
            for item in source_items(json_object(value)):
                for word in TOKEN.findall(item['text']):
                    if 4 <= len(word) <= 96 and len(terms) < 64:
                        terms[word] = None
        # Replace complete slices from the end after processing output-only slots.
        # Attach current work to the newest checkpoint that actually fits.
        replacements = []
        complete = set()
        progress = resume_state() if candidates and resume_state else None
        for step, entry in sorted(candidates.items(), key=lambda item:item[1]['start'], reverse=True):
            message, savings = self.archive.checkpoint(
                session, step, old_groups.get(step), terms, progress, self._slot, shorten_result)
            if savings > 0:
                complete.add(step)
                replacements.append((entry, message))
                progress = None
                saved += savings
        for group in self.groups[:-1]:
            if group['step'] in complete:
                continue
            for entry in group['entries']:
                content = self._content(session, group, entry)
                replacement = shorten_result(content, entry, group['step'], terms)
                savings = entry['bytes'] - len(replacement.encode())
                if savings > 0:
                    self._slot(session.kind,projected,group,entry,replacement)
                    self.released.add((group['step'],entry['id']))
                    saved += savings
        for entry, message in replacements:
            projected[entry['start']:entry['end']] = [message]
        if self.archive:
            self.archive.released.update(complete)
        if not saved:
            return None
        self.projected_requests += 1
        self.content_bytes_saved += saved
        return projected

    @staticmethod
    def _slot(kind, history, group, entry, replacement=None):
        """Change only an output string, retaining protocol-native siblings/signatures."""
        index = entry['index']
        if kind in ('openai_compatible','openai_responses'):
            position = group['end'] - group['count'] + index
            msg = history[position]
            key = 'content' if kind == 'openai_compatible' else 'output'
            id_key = 'tool_call_id' if kind == 'openai_compatible' else 'call_id'
            if msg.get(id_key) != entry['id']:
                raise HarnessJournalError('compaction_result_changed')
            if replacement is not None:
                history[position] = {**msg,key:replacement}
            return msg[key]
        position = group['end'] - 1
        msg = copy.deepcopy(history[position]) if replacement is not None else history[position]
        if kind == 'anthropic':
            block = msg['content'][index]
            if block.get('type') != 'tool_result' or block.get('tool_use_id') != entry['id']:
                raise HarnessJournalError('compaction_result_changed')
            value = block['content']
            if replacement is not None:
                block['content'] = replacement
        else:
            block = msg['parts'][index]['functionResponse']
            if block.get('name') != entry['name'] or block.get('id',entry['id']) != entry['id']:
                raise HarnessJournalError('compaction_result_changed')
            value = block['response']['result']
            if replacement is not None:
                block['response']['result'] = replacement
        if replacement is not None:
            history[position] = msg
        return value

    def _content(self, session, group, entry):
        value = self._slot(session.kind,session.request_history,group,entry)
        if digest(value) != entry['hash']:
            raise HarnessJournalError('compaction_result_changed')
        if self.references is not None:
            return self.references.decode(self.references.encode(value))
        return value

    def _search_items(self, session, slot):
        payload = json_object(self._content(session,slot,slot))
        return payload.get('items',payload.get('pages',[]))

    def search_items(self, session):
        for slot in sorted(self.search_slots.values(),key=lambda s:(s['end'],s['index'])):
            yield from self._search_items(session,slot)

    def search_source(self, session, ref):
        slot = self.search_slots.get(ref.rpartition('/')[0])
        if slot:
            return next((item for item in self._search_items(session,slot) if item.get('ref') == ref), None)
        return None

    def recall(self, session, step, call_id, part='result'):
        if self.archive and step in self.archive.released:
            return self.archive.recall(session, step, part, call_id, self._slot)
        if part != 'result' or (step,call_id) not in self.released:
            return None
        for group in self.groups:
            if group['step'] == step:
                for entry in group['entries']:
                    if entry['id'] == call_id:
                        return self._content(session,group,entry)
        raise HarnessJournalError('compaction_result_changed')
