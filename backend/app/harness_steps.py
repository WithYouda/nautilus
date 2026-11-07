"""Index public fields of closed native steps without copying their bodies into the journal."""
import json

from .harness_journal import canonical, digest, HarnessJournalError
from .provider_messages import encode_message


def fields(value, required, optional=()):
    return isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional)


def public_text(kind, row):
    """A standalone assistant message, including an unsigned single-message native replay."""
    if not isinstance(row, dict):
        return None
    if kind == 'google' and fields(row, ('role', 'parts')) and row['role'] == 'model':
        blocks = row['parts']
        if isinstance(blocks, list) and all(fields(p, ('text',)) and isinstance(p['text'], str) for p in blocks):
            return ''.join(p['text'] for p in blocks)
    if row.get('role') != 'assistant':
        return None
    if fields(row, ('role', 'content')) and isinstance(row['content'], str):
        return row['content']
    if kind == 'anthropic' and fields(row, ('role', 'content')):
        block_type = 'text'
    elif (kind == 'openai_responses' and fields(row, ('role', 'content', 'type'), ('id', 'status'))
          and row['type'] == 'message' and row.get('status', 'completed') == 'completed'):
        block_type = 'output_text'
    else:
        return None
    blocks = row['content']
    if isinstance(blocks, list) and all(fields(b, ('type', 'text'), ('annotations',) if kind == 'openai_responses' else ())
                                        and not b.get('annotations') and b['type'] == block_type
                                        and isinstance(b['text'], str) for b in blocks):
        return ''.join(b['text'] for b in blocks)
    return None


def public_step(kind, turn):
    """Return paths into the native assistant response, only for recognized public shapes."""
    native = turn.continuation
    texts, arguments = [], []
    if kind == 'openai_compatible':
        if (not fields(native, ('role','content','tool_calls'), ('reasoning_content',)) or native['role'] != 'assistant'
                or native['content'] is not None and not isinstance(native['content'], str)):
            return None
        if native['content']:
            texts.append([0,'content'])
        for i, call in enumerate(native['tool_calls']):
            if not (fields(call, ('type','id','function')) and call['type'] == 'function'
                    and fields(call['function'], ('name','arguments'))):
                return None
            arguments.append((call['id'],call['function']['name'],[0,'tool_calls',i,'function','arguments']))
    elif kind == 'openai_responses':
        for i, item in enumerate(native):
            if fields(item, ('type','call_id','name','arguments'), ('id','status')) and item['type'] == 'function_call':
                if item.get('status','completed') != 'completed' or not isinstance(item['arguments'], str):
                    return None
                arguments.append((item['call_id'],item['name'],[i,'arguments']))
            elif public_text(kind,item) is not None and isinstance(item.get('content'), list):
                texts.extend([i,'content',j,'text'] for j in range(len(item['content'])))
            else:
                return None
    elif kind == 'anthropic':
        for i, block in enumerate(native):
            if fields(block, ('type','text')) and block['type'] == 'text' and isinstance(block['text'], str):
                texts.append([0,'content',i,'text'])
            elif fields(block, ('type','id','name','input')) and block['type'] == 'tool_use':
                arguments.append((block['id'],block['name'],[0,'content',i,'input']))
            else:
                return None
    elif kind == 'google':
        if not fields(native, ('role','parts')) or native['role'] != 'model':
            return None
        for i, part in enumerate(native['parts']):
            if fields(part, ('text',)) and isinstance(part['text'], str):
                texts.append([0,'parts',i,'text'])
            elif fields(part, ('functionCall',)) and fields(part['functionCall'], ('name','args'), ('id',)):
                fn = part['functionCall']
                arguments.append((fn.get('id') or f'google-local-{i}',fn['name'],[0,'parts',i,'functionCall','args']))
            else:
                return None
    if [(id_, name) for id_, name, _ in arguments] != [(c.id, c.name) for c in turn.calls]:
        return None
    return texts, arguments


def at_path(rows, path):
    value = rows
    for key in path:
        value = value[key]
    return value


def argument_text(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def preview(text, limit=160):
    return text if len(text) <= limit * 2 else text[:limit] + ' … ' + text[-limit:]


class StepArchive:
    def __init__(self, references, minimum):
        self.references = references
        self.minimum = minimum
        self.entries = {}
        self.released = set()
        self.prior_indexed = False

    def snapshot(self):
        return {'entries':self.entries, 'released':sorted(self.released), 'prior_indexed':self.prior_indexed}

    def restore(self, saved):
        self.entries = saved['entries']
        self.released = set(saved['released'])
        self.prior_indexed = saved['prior_indexed']

    def _index(self, step, rows, start, texts, calls, public_bytes):
        if public_bytes >= self.minimum:
            self.entries[step] = {'start':start,'end':start+len(rows),'digest':digest(rows),
                                  'bytes':public_bytes,'texts':texts,'calls':[list(call) for call in calls]}

    def admit(self, session, step, start, turn):
        if turn.completion != 'complete' or any(c.name == 'harness_recall' for c in turn.calls):
            return
        public = public_step(session.kind, turn)
        if public is None:
            return
        rows = session.request_history[start:]
        texts, calls = public
        assistant = ''.join(at_path(rows,path) for path in texts)
        if '<think>' in assistant or '</think>' in assistant:
            return
        size = len(assistant.encode())
        for call, (_, _, path) in zip(turn.calls, calls, strict=True):
            raw = at_path(rows, path)
            if raw != call.arguments and (not isinstance(raw, dict) or raw != json.loads(call.arguments)):
                return
            size += len(call.arguments.encode())
        self._index(step, rows, start, texts, calls, size)

    def index_prior(self, session):
        if self.prior_indexed:
            return
        for pos in session.prior_assistant_positions():
            row = session.request_history[pos]
            content = public_text(session.kind, row)
            if content and '<think>' not in content and '</think>' not in content:
                self._index(f'history-{pos}', [row], pos, [], [], len(content.encode()))
        self.prior_indexed = True

    def read(self, session, entry):
        rows = session.request_history[entry['start']:entry['end']]
        if digest(rows) != entry['digest']:
            raise HarnessJournalError('compaction_step_changed')
        if self.references:
            rows = self.references.decode(self.references.encode(rows))
        if entry['calls']:
            text = ''.join(at_path(rows,path) for path in entry['texts'])
        else:
            text = public_text(session.kind, rows[0])
        return rows, text

    def checkpoint(self, session, step, group, terms, progress, slot, shorten):
        entry = self.entries[step]
        rows, text = self.read(session, entry)
        summary = {'step':step,'lookup':{'tool':'harness_recall','step':step,
                   'parts':['assistant','arguments','result'] if group else ['assistant']}}
        if text:
            summary['assistant'] = preview(text)
        if group:
            calls = []
            for i,(id_,name,path) in enumerate(entry['calls']):
                field = {'id':id_, 'name':name, 'index':i}
                result = slot(session.kind, rows, {**group,'end':len(rows)}, field)
                calls.append({'call_id':id_, 'name':name, 'arguments':preview(argument_text(at_path(rows,path))),
                              'result': result if len(result) <= 320 else json.loads(shorten(result,field,step,terms))})
            summary['completed_calls'] = calls
        if progress:
            summary['current_artifact_work'] = progress
        projected = encode_message({'role':'assistant','content':canonical(summary)}, session.kind)
        if session.kind == 'openai_compatible' and 'reasoning_content' in rows[0]:
            projected['reasoning_content'] = rows[0]['reasoning_content']
        saved = len(canonical(rows).encode()) - len(canonical([projected]).encode())
        return projected, saved

    def recall(self, session, step, part, call_id, slot):
        if step not in self.released:
            return None
        entry = self.entries[step]
        rows, text = self.read(session, entry)
        if part == 'assistant':
            return text if call_id is None else None
        for i,(id_,name,path) in enumerate(entry['calls']):
            if id_ != call_id:
                continue
            if part == 'arguments':
                return argument_text(at_path(rows,path))
            if part == 'result':
                return slot(session.kind, rows, {'end':len(rows),'count':len(entry['calls'])},
                            {'id':id_,'name':name,'index':i})
        return None
