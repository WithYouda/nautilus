"""Line-oriented HTML view of a generated work, used only for displaying edits."""
import json
from difflib import SequenceMatcher


def source_lines(code):
    spec = json.loads(code)
    return '\n'.join(('<style>', spec['css'], '</style>', spec['html'], '<script>',
                      spec['jsFunctions'], *spec['jsExpressions'], '</script>')).splitlines()


def changed_lines(before, after):
    old, new = source_lines(before), source_lines(after)
    rows = []
    for group in SequenceMatcher(None, old, new).get_grouped_opcodes(n=1):
        if rows:
            rows.append({'kind': 'gap', 'text': ''})
        for op, i, end_i, j, end_j in group:
            if op in ('delete', 'replace'):
                rows.extend({'kind': 'del', 'text': line} for line in old[i:end_i])
            if op != 'delete':
                kind = 'context' if op == 'equal' else 'add'
                rows.extend({'kind': kind, 'number': k + 1, 'text': new[k]} for k in range(j, end_j))
    return rows
