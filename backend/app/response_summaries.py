"""Reconcile Responses public summary deltas with completed summary snapshots."""


class PublicSummaries:
    def __init__(self):
        self.by_id = {}
        self.by_index = {}
        self.last = {}

    def _item(self, item_id, index):
        item = self.by_id.get(item_id) if item_id else None
        if item is None and isinstance(index, int):
            item = self.by_index.get(index)
        if item is None:
            # Some gateways omit the identity on deltas but supply it at done.
            item = self.last if not self.by_index and not self.by_id or (not item_id and index is None) else {}
        if isinstance(item_id, str):
            self.by_id[item_id] = item
        if isinstance(index, int):
            self.by_index[index] = item
        self.last = item
        return item

    def _complete(self, item, index, text):
        if not isinstance(text, str):
            return
        prefix = item.get(index, '')
        if text.startswith(prefix) and len(text) > len(prefix):
            item[index] = text
            yield text[len(prefix):]

    def _snapshot(self, value, index):
        if not isinstance(value, dict) or value.get('type') != 'reasoning':
            return
        item = self._item(value.get('id'), index)
        for position, summary in enumerate(value.get('summary') or []):
            if isinstance(summary, dict) and summary.get('type') == 'summary_text':
                yield from self._complete(item, position, summary.get('text'))

    def observe(self, kind, body):
        if kind.startswith('response.reasoning_summary_'):
            item = self._item(body.get('item_id'), body.get('output_index'))
            index = body.get('summary_index', 0)
            if kind == 'response.reasoning_summary_text.delta' and isinstance(body.get('delta'), str):
                item[index] = item.get(index, '') + body['delta']
            elif kind == 'response.reasoning_summary_text.done':
                yield from self._complete(item, index, body.get('text'))
            elif kind == 'response.reasoning_summary_part.done':
                yield from self._complete(item, index, (body.get('part') or {}).get('text'))
        elif kind in {'response.output_item.added', 'response.output_item.done'}:
            yield from self._snapshot(body.get('item'), body.get('output_index'))
        elif kind == 'response.completed':
            for index, value in enumerate((body.get('response') or {}).get('output') or []):
                yield from self._snapshot(value, index)
