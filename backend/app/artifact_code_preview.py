"""Read a bounded, display-only excerpt from real streaming artifact arguments."""
import time

from pydantic_core import from_json

from .generative_ui import MAX_BYTES

TOOLS = {'artifact_create', 'artifact_propose', 'artifact_edit', 'artifact_repair'}


def _object(value):
    if isinstance(value, str):
        if len(value) > MAX_BYTES * 4:
            return {}
        try:
            value = from_json(value, allow_partial='trailing-strings', cache_strings=False)
        except (ValueError, RecursionError, UnicodeError):
            return {}
    return value if isinstance(value, dict) else {}


def source_text(args, spec):
    pieces = []
    for key, value in spec.items():
        if key in ('html', 'css', 'jsFunctions') and isinstance(value, str):
            pieces.append(value)
        elif key == 'jsExpressions' and isinstance(value, list):
            pieces.extend(item for item in value if isinstance(item, str))
    if isinstance(args.get('edits'), list):
        pieces.extend(edit['new_string'] for edit in args['edits']
                      if isinstance(edit, dict) and isinstance(edit.get('new_string'), str))
    return '\n'.join(piece for piece in pieces if piece)


class CodePreview:
    def __init__(self, publish, offered):
        self.publish = publish
        self.allowed = TOOLS.intersection(tool['name'] for tool in offered)
        self.last = {}
        self.call_keys = {}

    def bind(self, key, call_id):
        if key in self.last and self.last[key][1][1] and isinstance(call_id, str):
            self.call_keys[call_id] = str(key)

    def sample(self, key, name, read, *, final=False):
        if not self.publish or not isinstance(name, str) or name not in self.allowed:
            return
        now = time.monotonic()
        tick, previous = self.last.get(key, (-float('inf'), None))
        if not final and now - tick < .085:
            return
        args = _object(read())
        spec = _object(args.get('spec') or args.get('code'))
        text = source_text(args, spec)
        # Shift the excerpt in blocks so ordinary updates append to a stable prefix.
        start = max(0, (len(text) - 8192) // 4096 * 4096)
        snapshot = text[start:]
        self.last[key] = (now, (start, snapshot))
        if snapshot and (start, snapshot) != previous:
            self.publish(str(key), snapshot, start, name, spec)
