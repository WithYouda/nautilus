"""Ordered, timed presentation of actual model/tool events (never synthetic reasoning)."""
from __future__ import annotations

import asyncio
import copy
import json
import time
from datetime import datetime, timezone

from .providers import ProviderError
from .content_resources import ensure_capacity


def stamp():
    return datetime.now(timezone.utc).isoformat()


def interrupt_trace(value, status='interrupted'):
    """Seal a saved trace without counting server downtime as model thinking."""
    trace = copy.deepcopy(value)
    if not trace or trace.get('status') != 'running':
        return trace
    trace['status'] = status
    trace['finished_at'] = trace.get('updated_at', trace.get('started_at'))
    for part in trace.get('parts', []):
        if part.get('status') == 'running':
            part['status'] = status
            part['finished_at'] = trace['finished_at']
        for step in part.get('check_steps', []):
            if step.get('status') == 'pending':
                step['status'] = 'not_run'
            elif step.get('status') == 'running':
                step['status'] = 'interrupted'
    return trace


class GenerationRecorder:
    def __init__(self, publish, *, clock=time.monotonic):
        self.publish = publish
        self.clock = clock
        self.started = clock()
        self.pending_flush = None
        self.last_publish = -float('inf')
        self.trace = {'version': 1, 'status': 'running', 'started_at': stamp(), 'elapsed_ms': 0, 'parts': []}
        self.active = None
        self.beginnings = {}
        self.native = None
        self.usage_requests = {}
        self.next_part_id = 0
        self.model_part_start = 0

    def record_usage(self, sequence, fields, elapsed_ms):
        if self.trace['status'] != 'running':
            return
        request = self.usage_requests.setdefault(sequence, {})
        request.update(fields)
        request['generation_ms'] = max(request.get('generation_ms', 0), round(elapsed_ms))
        latest = self.usage_requests[max(self.usage_requests)]
        if all(type(latest.get(key)) is int for key in ('input_tokens', 'output_tokens')):
            self.trace['last_provider_usage'] = {key: latest[key] for key in ('input_tokens', 'output_tokens')}
        else:
            self.trace.pop('last_provider_usage', None)
        requests = list(self.usage_requests.values())
        # A missing step is not zero; never present a partial sum as a full-answer total.
        self.trace['usage'] = {
            key: sum(item[key] for item in requests) if all(key in item for item in requests) else None
            for key in ('input_tokens', 'output_tokens', 'cached_tokens')
        }
        self.trace['usage'].update(generation_ms=sum(item['generation_ms'] for item in requests), requests=len(requests))
        self.flush(force=True)

    def _new(self, kind, **fields):
        ensure_capacity((len(self.trace['parts']) + 1) * 1024)
        self.next_part_id += 1
        part = {'id': f"part-{self.next_part_id}", 'type': kind, 'status': 'running',
                'started_at': stamp(), 'duration_ms': 0, **fields}
        self.beginnings[part['id']] = self.clock()
        self.trace['parts'].append(part)
        return part

    def _close(self, part, status='succeeded'):
        if part and part['status'] == 'running':
            part.update(status=status, finished_at=stamp(), duration_ms=max(0, round((self.clock() - self.beginnings[part['id']]) * 1000)))

    def boundary(self):
        for part in self.trace['parts'][self.model_part_start:]:
            if part['type'] == 'code':
                self._close(part)
        self._close(self.active)
        self.active = None
        self.flush(force=True)

    def start_compaction(self, before_tokens):
        self._close(self.active)
        self.active = None
        part = self._new('activity', name='context_compaction', label='正在压缩较早上下文…',
                         before_tokens=before_tokens)
        self.flush(force=True)
        return part

    def end_compaction(self, part, after_tokens=None):
        self._close(part, 'failed' if after_tokens is None else 'succeeded')
        if after_tokens is None:
            part['label'] = '上下文压缩失败'
        else:
            part.update(label=f"已压缩上下文 · {part['duration_ms'] / 1000:.1f}s", after_tokens=after_tokens)
        self.flush(force=True)

    def observe(self, chunk):
        if chunk.kind == 'model_start':
            self.model_part_start = len(self.trace['parts'])
            self._close(self.active)
            self.active = self._new('activity', label='模型调用')
            self.flush(force=True)
        elif chunk.kind == 'artifact_code':
            info = json.loads(chunk.text)
            part = next((p for p in reversed(self.trace['parts'])
                         if p['type'] == 'code' and p['call_id'] == info['key']), None)
            if part is None:
                if self.active and self.active['type'] != 'code':
                    self._close(self.active)
                part = self._new('code', call_id=info['key'])
            self.active = part
            part.update({k: info[k] for k in ('text', 'offset', 'name', 'label') if k in info})
            self.flush(force=True)
        elif chunk.kind in {'content', 'reasoning'}:
            if not chunk.text:
                return
            kind = 'text' if chunk.kind == 'content' else 'reasoning'
            new = self.active is None or self.active['type'] != kind
            if new:
                self._close(self.active)
                self.active = self._new(kind, text='')
            self.active['text'] += chunk.text
            self.flush(force=new)
        elif chunk.kind == 'turn_end':
            self.boundary()
        elif chunk.kind == 'tool_start':
            self._close(self.active)
            self.active = None
            info = json.loads(chunk.text)
            self._new('tool', **info)
            self.flush(force=True)
        elif chunk.kind == 'tool_end':
            info = json.loads(chunk.text)
            part = next((part for part in reversed(self.trace['parts']) if part.get('call_id') == info['call_id']), None)
            if part:
                observed = {step.get('index'): step for step in part.get('check_steps', []) if isinstance(step, dict)}
                final_steps = info.get('check_steps')
                if isinstance(final_steps, list):
                    merged = []
                    for step in final_steps:
                        previous = observed.get(step.get('index')) if isinstance(step, dict) else None
                        if previous and previous.get('status') != 'pending' and step.get('status') == 'not_run':
                            status = 'interrupted' if previous.get('status') == 'running' else previous.get('status')
                            merged.append({**previous, 'status': status})
                        else:
                            merged.append(step)
                    info['check_steps'] = merged
                self._close(part, info.get('status', 'succeeded'))
                part.update({key: value for key, value in info.items() if key not in {'status', 'duration_ms'}})
                self.flush(force=True)
        elif chunk.kind == 'tool_progress':
            info = json.loads(chunk.text)
            part = next((part for part in reversed(self.trace['parts']) if part.get('call_id') == info.get('call_id')), None)
            if part and part.get('name') == 'generate_image' and part.get('status') == 'running' and isinstance(info.get('call_args'), dict):
                part.setdefault('call_args', {}).update(info['call_args'])
                self.flush(force=True)
                return
            if part and part.get('name') == 'artifact_edit' and part.get('status') == 'running' and 'edit_rows' in info:
                part['edit_rows'] = info['edit_rows']
                self.flush(force=True)
                return
            step = info.get('check_step')
            if part and part.get('status') == 'running' and isinstance(step, dict):
                steps = part.setdefault('check_steps', [])
                index = step.get('index')
                existing = next((position for position, item in enumerate(steps) if item.get('index') == index), None)
                if existing is None:
                    steps.append(step)
                else:
                    steps[existing] = step
                self.flush(force=True)

    def reset_model(self, *, keep_reasoning=False):
        """Withdraw this attempt's provisional answer before the next model request."""
        self._close(self.active)
        parts = self.trace['parts']
        tail = parts[self.model_part_start:]
        del parts[self.model_part_start:]
        for part in tail:
            if keep_reasoning and part['type'] != 'text':
                parts.append(part)
            else:
                self.beginnings.pop(part.get('id'), None)
        self.active = None
        self.flush(force=True)

    def native_event(self, trace, kind):
        status = trace.get('status')
        explicit = [p for p in self.trace['parts'] if p.get('name') == 'native_search' and p.get('call_id')]
        if explicit:
            # Citations sometimes arrive with the answer. They can be assigned
            # to a single call only when the provider made exactly one search.
            if len(explicit) == 1 and status == 'succeeded':
                part = explicit[0]
                result = part.get('result')
                if result:
                    changed = False
                    if trace.get('items') and not result.get('items'):
                        result['items'] = copy.deepcopy(trace['items'])
                        changed = True
                    if trace.get('query') and not part.get('query'):
                        result['query'] = part['query'] = trace['query']
                        changed = True
                    if changed:
                        self.flush(force=True)
            return
        if status == 'running' and not (trace.get('items') or trace.get('query')):
            return
        if status in {'off', 'queued', 'not_used'}:
            return
        if self.native is None:
            self._close(self.active)
            self.active = None
            self.native = self._new('tool', name='native_search', service_name=trace.get('service_name'))
        if trace.get('query'):
            self.native['query'] = trace['query']
        self.native['result'] = copy.deepcopy(trace)
        if status in {'succeeded', 'failed'}:
            self._close(self.native, status)
        self.flush(force=True)

    def flush(self, *, force=False):
        tick = self.clock()
        self.trace['elapsed_ms'] = max(0, round((tick - self.started) * 1000))
        self.trace['updated_at'] = stamp()
        for part in self.trace['parts']:
            if part['status'] == 'running':
                part['duration_ms'] = max(0, round((tick - self.beginnings[part['id']]) * 1000))
        if force or tick - self.last_publish >= .2:
            if self.pending_flush is not None:
                self.pending_flush.cancel()
                self.pending_flush = None
            self.last_publish = tick
            self.publish(copy.deepcopy(self.trace))
        elif self.pending_flush is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self.pending_flush = loop.call_later(.2 - (tick - self.last_publish), self._publish_tail)

    def _publish_tail(self):
        self.pending_flush = None
        if self.trace['status'] == 'running':
            try:
                self.flush(force=True)
            except asyncio.CancelledError:
                pass  # The owning request was canceled between deltas.

    def finish(self, status, message=None):
        if self.trace['status'] != 'running':
            return
        if status == 'failed' and isinstance(message, str) and message.strip():
            activity = next((part for part in reversed(self.trace['parts'])
                             if part.get('type') == 'activity' and part.get('label') == '模型调用'
                             and part.get('status') == 'running'), None)
            if activity is None:
                activity = self._new('activity', label='本轮未完成')
            activity['message'] = message.strip()[:800]
        for part in self.trace['parts']:
            for step in part.get('check_steps', []):
                if step.get('status') == 'pending':
                    step['status'] = 'not_run'
                elif step.get('status') == 'running':
                    step['status'] = 'interrupted'
            self._close(part, status)
        self.trace.update(status=status, finished_at=stamp())
        self.flush(force=True)
