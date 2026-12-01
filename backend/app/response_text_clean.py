"""Remove Responses presentation markers before publishing text or saving message snapshots."""
import copy
import re


_ACTIONS = ('search', 'view', 'news', 'image', 'fetch', 'product')
_REF = r'turn[0-9]+(?:' + '|'.join(_ACTIONS) + r')[0-9]*'
_MARKER = re.compile(r'cite\s+' + _REF + r'(?:\(\))*(?:\s+' + _REF + r'(?:\(\))*)*')
_OLD = re.compile(r'【[0-9]+(?:[:：][0-9]+)?†[^】]{1,40}】')
_START = re.compile('[\ue200【c]')
_LIMIT = 4096


def _partial_ref(text):
    if 'turn'.startswith(text):
        return True
    match = re.fullmatch(r'turn[0-9]+([a-z]*)', text)
    return bool(match and any(action.startswith(match[1]) for action in _ACTIONS))


def _possible(text):
    if text.startswith('【'):
        return bool(re.fullmatch(r'【[0-9]*(?:[:：][0-9]*)?(?:†[^】]{0,40})?', text))
    if 'cite'.startswith(text):
        return True
    match = re.fullmatch(r'cite\s+(\S*)', text)
    return bool(match and _partial_ref(match[1]))


class ResponseTextCleaner:
    def __init__(self):
        self.tail = ''
        self.in_control = False
        self.previous = ''

    def feed(self, text, *, final=False):
        data = self.tail + text
        self.tail = ''
        out = []
        pos = 0
        while pos < len(data):
            if self.in_control:
                end = data.find('\ue201', pos)
                if end < 0:
                    break
                self.in_control = False
                pos = end + 1
                continue
            marker = _START.search(data, pos)
            end = marker.start() if marker else len(data)
            if end > pos:
                out.append(data[pos:end])
                self.previous = data[end - 1]
            if not marker:
                break
            pos = end
            ch = data[pos]
            if ch == '\ue200':
                self.in_control = True
                pos += 1
                continue
            eligible = ch != 'c' or not (self.previous.isascii() and (self.previous.isalnum() or self.previous == '_'))
            match = (_OLD if ch == '【' else _MARKER).match(data, pos) if eligible else None
            if match:
                end = match.end()
                rest = data[end:]
                if ch == 'c':
                    if not final and len(data) - pos < _LIMIT and (
                        not rest or rest == '(' or rest[0].isspace() and _partial_ref(rest.lstrip())
                    ):
                        self.tail = data[pos:]
                        break
                    if rest and (rest[0].isascii() and (rest[0].isalnum() or rest[0] == '_')):
                        match = None
                if match:
                    pos = end
                    continue
            if not final and eligible and len(data) - pos < _LIMIT and _possible(data[pos:]):
                self.tail = data[pos:]
                break
            out.append(ch)
            self.previous = ch
            pos += 1
        return ''.join(out)


def clean_text(text):
    return ResponseTextCleaner().feed(text, final=True)


async def clean_response_events(events):
    cleaner = ResponseTextCleaner()
    for_flush = 'response.output_text.delta'
    async for event, body in events:
        kind = body.get('type') or event
        if kind == for_flush and isinstance(body.get('delta'), str):
            delta = cleaner.feed(body['delta'])
            if delta:
                yield event, {**body, 'delta': delta}
            continue
        if kind in {'response.completed', '[DONE]'}:
            tail = cleaner.feed('', final=True)
            if tail:
                yield for_flush, {'type': for_flush, 'delta': tail}
        if kind in {'response.completed', 'response.output_item.added', 'response.output_item.done'}:
            body = copy.deepcopy(body)
            for item in (body.get('response') or {}).get('output', []) or [body.get('item')]:
                if isinstance(item, dict) and item.get('type') == 'message':
                    for part in item.get('content') or []:
                        if isinstance(part, dict) and part.get('type') == 'output_text' and isinstance(part.get('text'), str):
                            part['text'] = clean_text(part['text'])
        yield event, body
