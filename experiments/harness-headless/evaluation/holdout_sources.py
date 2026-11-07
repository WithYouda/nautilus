"""H02 held-out selected-note task, reusing the N10 App/CLI execution paths.

Run serially: fixture/scorer injection is process-local and is always restored.
Only the frozen task and production tool results are exposed to contestants.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.knowledge import KnowledgeRun
import n10_app
import n10_native
from n06_app import sha


HERE = Path(__file__).resolve().parent
SUITE_FILE = HERE / 'holdout-sources.json'
CASE = json.loads(SUITE_FILE.read_text())
REF_FIELDS = ('version_id', 'material_id', 'start_line', 'end_line', 'sha256', 'retrieved_at', 'marker')
_ACTIVE = False


def fixture(_case=None):
    return dict(CASE['notes']), {}


def _key(item):
    return tuple(item.get(key) for key in REF_FIELDS)


def _items(content):
    try:
        value = json.loads(content)
    except (ValueError, TypeError):
        return []
    if not isinstance(value, dict):
        return []
    return value.get('items', []) if isinstance(value.get('items'), list) else [value]


class Evidence:
    """Match actual tool deliveries to registered, immutable source line ranges."""
    def __init__(self):
        self.registered = {}
        self.delivered = {}
        self.calls = []
        self.budgets = set()

    def register(self, knowledge, result):
        for item in _items(result['content']):
            if not isinstance(item, dict):
                continue
            reference = {key: item.get(key) for key in REF_FIELDS}
            path = item.get('relative_path')
            text = CASE['notes'].get(path)
            if (text is None or reference not in knowledge._references
                    or item.get('sha256') != sha(text.encode())
                    or type(item.get('start_line')) is not int or type(item.get('end_line')) is not int):
                continue
            start, end = item['start_line'], item['end_line']
            lines = text.splitlines()
            if not (1 <= start <= end <= len(lines)) or item.get('text') != '\n'.join(lines[start - 1:end]):
                continue
            self.registered[_key(item)] = {**reference, 'relative_path': path, 'text_sha256': sha(item['text'].encode())}

    def deliver(self, content, channel):
        for item in _items(content):
            if not isinstance(item, dict):
                continue
            source = self.registered.get(_key(item))
            if (source is not None and source['relative_path'] == item.get('relative_path')
                    and source['text_sha256'] == sha(str(item.get('text', '')).encode())):
                self.delivered[_key(item)] = {**source, 'delivery': channel}

    @contextmanager
    def observe(self, native):
        original_invoke = KnowledgeRun.invoke
        async def invoke(knowledge, name, params):
            self.budgets.add(knowledge.budget)
            call = {'name': name, 'arguments_sha256': sha(json.dumps(params, sort_keys=True).encode()), 'ok': False}
            self.calls.append(call)
            result = await original_invoke(knowledge, name, params)
            call.update(ok=True, result_sha256=sha(result['content'].encode()))
            self.register(knowledge, result)
            return result

        original_send = httpx.AsyncClient.send
        async def send(client, request, *args, **kwargs):
            response = await original_send(client, request, *args, **kwargs)
            if request.url.path.endswith('/chat/completions'):
                body = json.loads(request.content)
                if body.get('stream'):
                    for message in body.get('messages', []):
                        if message.get('role') == 'tool':
                            self.deliver(message.get('content'), 'app_provider_request')
            return response

        original_server = asyncio.start_unix_server
        async def server(callback, *args, **kwargs):
            class Writer:
                def __init__(inner, writer):
                    inner.writer = writer
                def __getattr__(inner, name):
                    return getattr(inner.writer, name)
                def write(inner, data):
                    inner.writer.write(data)
                    value = json.loads(data)
                    if isinstance(value, dict) and isinstance(value.get('result'), str):
                        self.deliver(value['result'], 'native_tool_reply')
            async def observed(reader, writer):
                return await callback(reader, Writer(writer))
            return await original_server(observed, *args, **kwargs)

        with ExitStack() as stack:
            stack.enter_context(patch.object(KnowledgeRun, 'invoke', invoke))
            stack.enter_context(patch.object(httpx.AsyncClient, 'send', send))
            if native:
                stack.enter_context(patch.object(asyncio, 'start_unix_server', server))
            yield

    def provenance(self, value):
        citations = value.get('citations') if isinstance(value, dict) else None
        checks = {}
        for claim, requirement in CASE['required_evidence'].items():
            markers = citations.get(claim) if isinstance(citations, dict) else None
            ok = (isinstance(markers, list) and bool(markers)
                  and all(isinstance(marker, str) and re.fullmatch(r'【资料[1-9][0-9]*】', marker) for marker in markers)
                  and len(set(markers)) == len(markers))
            covered = set()
            if ok:
                for marker in markers:
                    matching = [item for item in self.delivered.values()
                                if item['marker'] == marker and item['relative_path'] == requirement['path']]
                    if not matching:
                        ok = False
                    for item in matching:
                        covered.update(range(item['start_line'], item['end_line'] + 1))
            checks[claim] = bool(ok and set(requirement['lines']) <= covered)
        return checks


def _decode(answer):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('duplicate_json_key')
            value[key] = item
        return value
    def reject_constant(value):
        raise ValueError('non_json_constant')
    try:
        return json.loads(answer, object_pairs_hook=unique, parse_constant=reject_constant), True
    except (ValueError, TypeError):
        # Preserve separate content diagnostics for otherwise correct fenced JSON.
        match = re.fullmatch(r'\s*```(?:json)?\s*\n(.*?)\n```\s*', answer or '', re.S)
        if match:
            try:
                return json.loads(match[1], object_pairs_hook=unique, parse_constant=reject_constant), False
            except (ValueError, TypeError):
                pass
        return None, False


def _same_rows(actual, expected, fields):
    if not isinstance(actual, list) or len(actual) != len(expected) or not all(isinstance(row, dict) for row in actual):
        return False
    def rows(values):
        return sorted((tuple((field, type(row.get(field)).__name__, repr(row.get(field))) for field in fields) for row in values))
    return rows(actual) == rows(expected)


def _format(value):
    if not isinstance(value, dict) or set(value) != set(CASE['oracle']) | {'citations'}:
        return False
    if not isinstance(value.get('timetable'), list):
        return False
    for item in value['timetable']:
        if (not isinstance(item, dict) or not isinstance(item.get('class'), str)
                or item['class'] not in {'F1', 'F2', 'S1', 'S2', 'S3'}):
            return False
        fields = {'class', 'end', 'room'} if item['class'].startswith('F') else {'class', 'start', 'room'}
        if set(item) != fields or not all(isinstance(text, str) for text in item.values()):
            return False
        if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', item.get('start', item.get('end', ''))):
            return False
    walk = value.get('walking_times')
    if (not isinstance(walk, dict) or set(walk) != set(CASE['oracle']['walking_times'])
            or not all(type(minutes) is int for minutes in walk.values())):
        return False
    if not isinstance(value.get('pairs'), list) or not isinstance(value.get('best'), dict):
        return False
    for pair in [*value['pairs'], value['best']]:
        if (not isinstance(pair, dict) or set(pair) != {'first', 'second', 'remaining_minutes'}
                or not isinstance(pair.get('first'), str) or not isinstance(pair.get('second'), str)
                or type(pair.get('remaining_minutes')) is not int):
            return False
    citations = value.get('citations')
    return (isinstance(citations, dict) and set(citations) == {'timetable', 'walking_times'}
            and all(isinstance(markers, list) and bool(markers)
                    and all(isinstance(marker, str) for marker in markers) for markers in citations.values()))


def grade(answer, evidence):
    value, json_only = _decode(answer)
    value = value if isinstance(value, dict) else {}
    expected = CASE['oracle']
    timetable = value.get('timetable')
    if isinstance(timetable, list):
        normalized = [dict(item, time=item.get('end', item.get('start'))) if isinstance(item, dict) else item for item in timetable]
        target = [dict(item, time=item.get('end', item.get('start'))) for item in expected['timetable']]
        right_times = _same_rows(normalized, target, ('class', 'time', 'room'))
    else:
        right_times = False
    best = value.get('best')
    semantics = {
        'authoritative_timetable': right_times,
        'walking_times': value.get('walking_times') == expected['walking_times']
                         and isinstance(value.get('walking_times'), dict)
                         and all(type(minutes) is int for minutes in value['walking_times'].values()),
        'all_and_only_feasible_pairs': _same_rows(value.get('pairs'), expected['pairs'], ('first', 'second', 'remaining_minutes')),
        'unique_best': isinstance(best, dict) and all(type(best.get(key)) is type(val) and best.get(key) == val
                                                    for key, val in expected['best'].items()),
    }
    provenance = evidence.provenance(value)
    checks = {'content_correct': all(semantics.values()),
              'importable_format': bool(json_only and _format(value)
                                        and len(answer.encode()) <= CASE['max_answer_bytes']),
              'registered_provenance': all(provenance.values())}
    return {'checks': checks, 'content_checks': semantics, 'provenance_checks': provenance,
            'reward': int(all(checks.values()))}


def manifest():
    return {'case_id': 'H02', 'suite_version': CASE['suite_version'], 'grader_contract': CASE['grader'],
            'suite_sha256': sha(SUITE_FILE.read_bytes()), 'grader_sha256': sha(Path(__file__).read_bytes()),
            'task_sha256': sha(CASE['task'].encode()), 'fixture_sha256': {path: sha(text.encode()) for path, text in CASE['notes'].items()},
            'tool_schema_sha256': sha(json.dumps(KnowledgeRun.tools, ensure_ascii=False, sort_keys=True).encode()),
            'limits': {key: CASE[key] for key in ('main_wall_limit_seconds', 'provider_timeout_seconds', 'tool_call_limit', 'max_answer_bytes')}}


@contextmanager
def _injection(evidence, native):
    global _ACTIVE
    if _ACTIVE:
        raise RuntimeError('H02 must run serially or in separate processes')
    _ACTIVE = True
    def scorer(answer, _readings, _refs):
        return grade(answer, evidence)['checks']
    try:
        with ExitStack() as stack:
            for module in (n10_app, n10_native):
                stack.enter_context(patch.object(module, 'CASE', CASE))
                stack.enter_context(patch.object(module, 'fixture', fixture))
                stack.enter_context(patch.object(module, 'grade', scorer))
            stack.enter_context(patch.object(n10_native, 'SUITE', SUITE_FILE))
            stack.enter_context(evidence.observe(native))
            yield
    finally:
        _ACTIVE = False


def _write(output, product, result):
    if output is None:
        return
    path = Path(output)
    if path.suffix != '.json':
        path.mkdir(parents=True, exist_ok=True)
        path = path / f'H02-{product}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        stream.write(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    path.chmod(0o600)


async def run(product, args, output=None):
    """One paid trial only when explicitly invoked by the external orchestrator."""
    if product not in CASE['products']:
        raise ValueError('product_not_in_H02_suite')
    evidence = Evidence()
    start = time.monotonic()
    result = {**manifest(), 'product': product, 'started_at': datetime.now(timezone.utc).isoformat(),
              'reward': 0, 'usage': None, 'billed_usd': None, 'failure': None}
    native = not product.startswith('nautilus-')
    options = SimpleNamespace(**vars(args))
    options.product = product
    options.desktop_trial = Path(options.desktop_trial) if options.desktop_trial else None
    options.node = Path(options.node) if getattr(options, 'node', None) else None
    if getattr(options, 'mcp_python', None):
        options.mcp_python = Path(options.mcp_python).absolute()
    try:
        with _injection(evidence, native):
            if native:
                raw = await n10_native.trial(product, options)
            else:
                if options.desktop_trial is None:
                    raise ValueError('missing_provider')
                if product == 'nautilus-core' and (options.node is None or not options.node.is_file()):
                    raise FileNotFoundError('missing_executable')
                options.mode = 'legacy' if product == 'nautilus-legacy' else 'natural'
                options.suite = SUITE_FILE.name
                # TestClient and send are synchronous; retain injection until the worker finishes.
                raw = await asyncio.to_thread(n10_app.run, options)
        result.update(raw)
        result.update(manifest(), product=product, case_id='H02', billed_usd=None)
        scored = grade(raw.get('answer', ''), evidence)
        failure = raw.get('failure')
        if product.startswith('nautilus-') and raw.get('status') != 'succeeded':
            failure = raw.get('error_kind') or 'harness_protocol'
        capped = (raw.get('main_wall_seconds', float('inf')) <= CASE['main_wall_limit_seconds']
                  and len(evidence.calls) <= CASE['tool_call_limit']
                  and (not evidence.budgets or evidence.budgets == {CASE['tool_call_limit']}))
        result['checks'] = {**scored['checks'], 'within_caps': capped}
        if not failure and not all(result['checks'].values()):
            failure = 'verification' if capped else 'timeout/budget'
        result.update(reward=int(not failure and all(result['checks'].values())), failure=failure,
                      diagnostics={'content': scored['content_checks'], 'provenance': scored['provenance_checks'],
                                   'registered_evidence': list(evidence.registered.values()),
                                   'delivered_evidence': list(evidence.delivered.values()), 'knowledge_calls': evidence.calls,
                                   'knowledge_budgets': sorted(evidence.budgets),
                                   'delivery_scope': 'App model request or native tool host reply; no claim of private provider processing'})
    except (FileNotFoundError, ValueError, sqlite3.Error) as error:
        kind = 'missing_executable' if isinstance(error, FileNotFoundError) else 'missing_provider' if str(error) == 'missing_provider' else 'environment'
        result.update(failure=kind, main_wall_seconds=round(time.monotonic() - start, 3),
                      diagnostics={'exception_type': type(error).__name__}, checks={})
    except RuntimeError as error:
        if str(error) != 'This probe measures OpenAI-compatible requests':
            raise
        result.update(failure='unavailable_protocol', main_wall_seconds=round(time.monotonic() - start, 3),
                      diagnostics={'requires': 'openai_compatible'}, checks={})
    _write(output, product, result)
    return result


def _oracle(evidence):
    result = deepcopy(CASE['oracle'])
    result['citations'] = {claim: sorted({item['marker'] for item in evidence.delivered.values()
                                         if item['relative_path'] == requirement['path']})
                           for claim, requirement in CASE['required_evidence'].items()}
    return result


async def controls(node=None):
    """No model requests: real knowledge, negative graders, scripted App/CLI bridges."""
    result = {**manifest(), 'kind': 'scripted_controls', 'paid_model_requests': 0}
    evidence = Evidence()
    with tempfile.TemporaryDirectory(prefix='h02-controls-') as directory, _injection(evidence, False):
        with n10_native.knowledge_host(Path(directory)) as (knowledge, _, _, _):
            page = await knowledge.invoke('search_knowledge_base', {'query': '野外实验'})
            evidence.deliver(page['content'], 'control_tool_reply')
            items = _items(page['content'])
            timetable = next(item for item in items if item['relative_path'] == '野外实验排课.md')
            note = await knowledge.invoke('read_knowledge_note', {'version_id': timetable['version_id'],
                                                               'start_line': 1, 'end_line': timetable['total_lines']})
            evidence.deliver(note['content'], 'control_tool_reply')
    assert len(evidence.calls) == 2 and evidence.budgets == {4}
    correct = _oracle(evidence)
    valid = grade(json.dumps(correct, ensure_ascii=False), evidence)
    assert valid['reward'] == 1, valid
    cases = {}
    def reject(name, value, gate):
        scored = grade(json.dumps(value, ensure_ascii=False), evidence)
        assert not scored['checks'][gate] and not scored['reward'], (name, scored)
        cases[name] = scored['checks']
    stale = deepcopy(correct)
    next(item for item in stale['timetable'] if item['class'] == 'S3')['start'] = '13:50'
    reject('stale_start', stale, 'content_correct')
    wrong = deepcopy(correct); wrong['pairs'][2]['remaining_minutes'] = 5
    reject('wrong_slack', wrong, 'content_correct')
    wrong = deepcopy(correct); wrong['pairs'].append({'first': 'F2', 'second': 'S2', 'remaining_minutes': 6})
    reject('extra_infeasible_pair', wrong, 'content_correct')
    wrong = deepcopy(correct); wrong['pairs'][0]['second'] = 'S3'
    reject('duplicate_or_mismatched_pair', wrong, 'content_correct')
    wrong = deepcopy(correct); wrong['best'] = wrong['pairs'][0]
    reject('wrong_best', wrong, 'content_correct')
    wrong = deepcopy(correct); wrong['citations']['timetable'] = ['【资料999】']
    reject('unregistered_citation', wrong, 'registered_provenance')
    wrong = deepcopy(correct); wrong['citations']['timetable'] = correct['citations']['walking_times']
    reject('wrong_source_citation', wrong, 'registered_provenance')
    wrong = deepcopy(correct); wrong['pairs'][0]['remaining_minutes'] = '9'
    reject('number_as_string', wrong, 'importable_format')
    empty = Evidence(); empty.registered = dict(evidence.registered)
    assert not grade(json.dumps(correct), empty)['checks']['registered_provenance']
    cases['registered_but_not_delivered'] = grade(json.dumps(correct), empty)['checks']
    partial = Evidence()
    partial.delivered = {key: item for key, item in evidence.delivered.items() if item['end_line'] <= 4}
    assert not grade(json.dumps(correct), partial)['checks']['registered_provenance']
    cases['source_marker_without_authoritative_lines'] = grade(json.dumps(correct), partial)['checks']
    fenced = grade('```json\n' + json.dumps(correct) + '\n```', evidence)
    assert fenced['checks']['content_correct'] and fenced['checks']['registered_provenance'] and not fenced['checks']['importable_format']
    cases['fenced_json_only_format_fails'] = fenced['checks']
    duplicate = json.dumps(correct)[:-1] + ',"best":' + json.dumps(correct['best']) + '}'
    assert not grade(duplicate, evidence)['reward']
    cases['duplicate_json_key'] = grade(duplicate, evidence)['checks']
    result.update(positive=valid['checks'], negative_controls=cases,
                  accessible_in_tool_calls=len(evidence.calls), delivered_evidence=list(evidence.delivered.values()))
    # Independent arithmetic check, not the grader's equality implementation.
    times = {row['class']: row for row in CASE['oracle']['timetable']}
    minute = lambda text: int(text[:2]) * 60 + int(text[3:])
    walk = {frozenset(edge.split('-')): duration for edge, duration in CASE['oracle']['walking_times'].items() if '-' in edge}
    calculated = {}
    for first in ('F1', 'F2'):
        for second in ('S1', 'S2', 'S3'):
            left, right = times[first], times[second]
            travel = 0 if left['room'] == right['room'] else walk[frozenset((left['room'], right['room']))]
            calculated[f'{first}/{second}'] = minute(right['start']) - minute(left['end']) - travel
    assert calculated == {'F1/S1': 9, 'F1/S2': 5, 'F1/S3': 15, 'F2/S1': -14, 'F2/S2': -6, 'F2/S3': 10}
    result['hand_arithmetic'] = calculated
    if node:
        result['scripted_app'] = await _app_controls(Path(node))
    result['scripted_native_host'] = await _native_controls()
    return result


def _script(body):
    """Scripted provider sees real tool output; no frozen marker assumptions."""
    tool_messages = [message for message in body['messages'] if message.get('role') == 'tool']
    if not tool_messages:
        name, params = 'search_knowledge_base', {'query': '野外实验'}
    elif len(tool_messages) == 1:
        items = _items(tool_messages[0]['content'])
        timetable = next(item for item in items if item['relative_path'] == '野外实验排课.md')
        name, params = 'read_knowledge_note', {'version_id': timetable['version_id'], 'start_line': 1, 'end_line': timetable['total_lines']}
    else:
        answer = deepcopy(CASE['oracle'])
        all_items = [item for message in tool_messages for item in _items(message['content'])]
        answer['citations'] = {claim: sorted({item['marker'] for item in all_items if item['relative_path'] == need['path']})
                               for claim, need in CASE['required_evidence'].items()}
        return {'delta': {'content': json.dumps(answer, ensure_ascii=False)}, 'finish_reason': 'stop'}
    return {'delta': {'tool_calls': [{'index': 0, 'id': 'script-' + str(len(tool_messages)), 'type': 'function',
                                     'function': {'name': name, 'arguments': json.dumps(params)}}]}, 'finish_reason': 'tool_calls'}


async def _app_controls(node):
    from app.providers import ProviderConfig
    provider = ProviderConfig(base_url='https://fixture.invalid/v1', model='scripted-h02',
                              api_key='fixture-not-a-secret', provider_kind='openai_compatible')
    async def transport(_client, request, *args, **kwargs):
        assert request.url.host == 'fixture.invalid', 'controls must never call an external provider'
        body = json.loads(request.content)
        if not body.get('stream'):
            return httpx.Response(200, request=request, json={'choices': [{'message': {'content': 'H02'}}]})
        choice = _script(body)
        return httpx.Response(200, request=request, text='data: ' + json.dumps({'choices': [choice]}) + '\n\ndata: [DONE]\n\n')
    args = SimpleNamespace(node=node, desktop_trial=HERE, mcp_python=Path('/no-mcp-needed'), opencode='no-cli-needed')
    results = {}
    with patch.object(n10_app, 'default_provider', lambda _directory: provider), patch.object(httpx.AsyncClient, 'send', transport):
        for product in ('nautilus-legacy', 'nautilus-core'):
            row = await run(product, args)
            assert row['reward'] == 1, row
            assert len(row['diagnostics']['knowledge_calls']) == 2
            results[product] = {'reward': row['reward'], 'checks': row['checks'], 'executor': row['executor'],
                                'main_wall_seconds': row['main_wall_seconds']}
    return results


async def _native_controls():
    schema_hashes = []
    socket_path = None
    def command(product, config, args, root, prompt, board_socket, case, schema_file):
        nonlocal socket_path
        socket_path = board_socket
        schemas = json.loads(schema_file.read_text())
        assert schemas == KnowledgeRun.tools and case == 'N10'
        assert prompt.endswith(CASE['task']) and 'oracle' not in prompt
        schema_hashes.append(sha(schema_file.read_bytes()))
        return ['scripted-native-no-model'], {}, ''
    async def execute(cli, env, stdin, work, stream, deadline, start):
        assert not list(work.iterdir())
        async def call(name, args):
            reader, writer = await asyncio.open_unix_connection(socket_path)
            writer.write(json.dumps({'name': name, 'args': args}).encode() + b'\n')
            await writer.drain()
            value = json.loads(await reader.readline())
            writer.close(); await writer.wait_closed()
            assert 'error' not in value, value
            return value['result']
        page = await call('search_knowledge_base', {'query': '野外实验'})
        timetable = next(item for item in _items(page) if item['relative_path'] == '野外实验排课.md')
        note = await call('read_knowledge_note', {'version_id': timetable['version_id'], 'start_line': 1, 'end_line': timetable['total_lines']})
        answer = deepcopy(CASE['oracle'])
        items = _items(page) + _items(note)
        answer['citations'] = {claim: sorted({item['marker'] for item in items if item['relative_path'] == need['path']})
                               for claim, need in CASE['required_evidence'].items()}
        stream.text = json.dumps(answer, ensure_ascii=False)
        stream.completed = True
        return 0, ''
    args = SimpleNamespace(node=None, desktop_trial=None, mcp_python=Path('/no-mcp-needed'), opencode='no-cli-needed')
    results = {}
    with patch.object(n10_native, 'command', command), patch.object(n10_native, 'execute', execute):
        for product in CASE['products'][2:]:
            row = await run(product, args)
            assert row['reward'] == 1, row
            assert len(row['diagnostics']['knowledge_calls']) == 2
            results[product] = row['checks']
    assert len(set(schema_hashes)) == 1
    return results


async def main(args):
    if args.manifest:
        print(json.dumps(manifest(), ensure_ascii=False, indent=2))
    elif args.controls:
        print(json.dumps(await controls(args.node), ensure_ascii=False, indent=2))
    else:
        if not args.product:
            raise SystemExit('--product is required for real trials')
        for product in args.product:
            print(json.dumps(await run(product, args, args.output), ensure_ascii=False))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--product', choices=CASE['products'], action='append')
    cli.add_argument('--desktop-trial', type=Path)
    cli.add_argument('--node', type=Path)
    cli.add_argument('--mcp-python', type=Path)
    cli.add_argument('--opencode', default=shutil.which('opencode') or 'opencode')
    cli.add_argument('--output', type=Path)
    group = cli.add_mutually_exclusive_group()
    group.add_argument('--controls', action='store_true')
    group.add_argument('--manifest', action='store_true')
    asyncio.run(main(cli.parse_args()))
