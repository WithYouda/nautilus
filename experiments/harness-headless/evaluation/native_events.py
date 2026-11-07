"""Normalize public headless CLI events; do not persist reasoning, IDs or tool arguments."""


class NativeEvents:
    def __init__(self, product):
        self.product = product
        self.text = ''
        self.first_text = None
        self.tool_ids = set()
        self.completed = False
        self.error = ''
        self.model = None
        self.usage = []
        self.reported_usd = None
        self.additional = {}

    def visible(self, text, elapsed):
        if isinstance(text, str) and text.strip() and self.first_text is None:
            self.first_text = elapsed

    def accept(self, event, elapsed):
        if self.product == 'codex':
            self.codex(event, elapsed)
        elif self.product in ('claude-code', 'claude-code-deepseek'):
            self.claude(event, elapsed)
        elif self.product in ('opencode', 'opencode-deepseek'):
            self.opencode(event, elapsed)
        elif self.product == 'deepseek-harness':
            self.deepseek(event, elapsed)
        elif event.get('type') == 'result':
            self.completed = event['ok']
            self.error = event.get('error') or ''
            self.text = event['text']
            self.model = event['model']
            self.usage = [event.get('usage')]
            self.additional = {key: event.get(key) for key in ('protocol', 'app_elapsed_ms', 'executor', 'tools')}

    def codex(self, event, elapsed):
        kind = event.get('type')
        item = event.get('item') or {}
        if item.get('type') == 'agent_message':
            self.visible(item.get('text'), elapsed)
            if kind == 'item.completed':
                self.text = item.get('text', '')
        elif item.get('type') not in (None, 'reasoning') and kind in ('item.started', 'item.completed'):
            self.tool_ids.add(item['id'])
            if kind == 'item.completed':
                record = {key: item.get(key) for key in ('type', 'server', 'tool', 'status') if key in item}
                if item.get('error'):
                    record['error'] = str(item['error'])[:400]
                self.additional.setdefault('tools', []).append(record)
        if kind == 'turn.completed':
            self.completed = True
            self.usage.append(event.get('usage'))
        elif kind in ('error', 'turn.failed'):
            self.error = str(event.get('error') or event.get('message') or kind)

    def claude(self, event, elapsed):
        kind = event.get('type')
        if kind == 'system' and event.get('subtype') == 'init':
            self.model = event.get('model')
        elif kind == 'assistant':
            for block in event.get('message', {}).get('content', []):
                if block['type'] in ('tool_use', 'server_tool_use'):
                    self.tool_ids.add(block['id'])
                elif block['type'] == 'text':
                    self.visible(block.get('text'), elapsed)
        elif kind == 'result':
            self.completed = event.get('subtype') == 'success' and not event.get('is_error')
            self.text = event.get('result', '')
            self.usage = [event.get('usage')]
            self.reported_usd = event.get('total_cost_usd')
            self.additional['model_usage'] = event.get('modelUsage')
            if not self.completed:
                self.error = str(event.get('errors') or self.text or event.get('subtype'))

    def opencode(self, event, elapsed):
        kind = event.get('type')
        part = event.get('part') or {}
        if kind == 'text':
            self.visible(part.get('text'), elapsed)
            self.text += part.get('text', '')
        elif kind == 'tool_use':
            self.tool_ids.add(part.get('callID') or part['id'])
        elif kind == 'step_finish':
            self.completed = part.get('reason') == 'stop'
            self.usage.append(part.get('tokens'))
            self.additional.setdefault('step_reported_costs', []).append(part.get('cost'))
        elif kind == 'error':
            self.error = str(event.get('error', kind))

    def deepseek(self, event, elapsed):
        kind = event.get('type')
        if kind == 'text':
            self.visible(event.get('text'), elapsed)
        elif kind == 'tool_call':
            self.tool_ids.add(event['callId'])
        elif kind == 'status' and event.get('phase') == 'step_end':
            self.usage.append(event.get('usage'))
        elif kind == 'final':
            self.text = event.get('text', '')
            self.completed = True
        elif kind == 'error':
            self.error = str(event.get('error') or event.get('message') or 'DeepSeek error')
