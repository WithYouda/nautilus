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
    def __init__(self, threshold, references=None, *, pressure_only=False, context_tokens=None):
        self.threshold = threshold
        self.references = references
        self.pressure_only = pressure_only
        self.context_tokens = context_tokens if type(context_tokens) is int and context_tokens > 0 else None
        self.groups = []
        self.released = set()
        self.projected_requests = 0
        self.content_bytes_saved = 0

    def snapshot(self):
        return {'groups':self.groups, 'released':[list(pair) for pair in sorted(self.released)],
                'projected_requests':self.projected_requests,'content_bytes_saved':self.content_bytes_saved}

    def restore(self, state):
        self.groups = state['groups']
        self.released = {tuple(item) for item in state['released']}
        self.projected_requests = state['projected_requests']
        self.content_bytes_saved = state['content_bytes_saved']

    def admit(self, step, proof, turn, results, outcomes, end):
        # The native turn already matched Python's exact per-ID outcomes. Also
        # require the upstream session's balanced span and the identical call set.
        if proof is None:
            return
        ids = [call.id for call in turn.calls]
        if (proof.get('step') != step or proof.get('calls') != ids
                or sorted(proof.get('results', [])) != sorted(ids)):
            raise HarnessJournalError('compaction_group_mismatch')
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

    def project(self, session, usage=(), *, overflow=False):
        if self.pressure_only and not overflow and not self.released:
            recent = usage[-1] if usage and usage[-1] else {}
            occupied = recent.get('prompt_tokens', 0) + recent.get('output_tokens', 0)
            if not self.context_tokens or occupied < self.context_tokens * 0.8:
                return None
        if len(self.groups) < 2:
            return None
        if not overflow and not self.released and sum(entry['bytes'] for g in self.groups for entry in g['entries']) < self.threshold:
            return None
        projected = session.request_history.copy()
        saved = 0
        recent = self.groups[-1]
        terms = {}
        for slot in recent['evidence']:
            value = self._slot(session.kind,session.request_history,recent,slot)
            for item in source_items(json_object(value)):
                for word in TOKEN.findall(item['text']):
                    if 4 <= len(word) <= 96 and len(terms) < 64:
                        terms[word] = None
        for group in self.groups[:-1]:
            for entry in group['entries']:
                content = self._content(session, group, entry)
                replacement = shorten_result(content, entry, group['step'], terms)
                savings = entry['bytes'] - len(replacement.encode())
                if savings > 0:
                    self._slot(session.kind,projected,group,entry,replacement)
                    self.released.add((group['step'],entry['id']))
                    saved += savings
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

    def recall(self, session, step, call_id):
        if (step,call_id) not in self.released:
            return None
        for group in self.groups:
            if group['step'] == step:
                for entry in group['entries']:
                    if entry['id'] == call_id:
                        return self._content(session,group,entry)
        raise HarnessJournalError('compaction_result_changed')
