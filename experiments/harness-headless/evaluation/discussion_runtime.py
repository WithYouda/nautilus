"""Measure one synthetic submitted-question discussion through the normal App HTTP API.

Scripted smoke (no network/model fees)::

    PYTHONPATH=backend:backend/tests:experiments/harness-headless/evaluation \
      .venv/bin/python experiments/harness-headless/evaluation/discussion_runtime.py \
      --structured --output tmp/harness-discussion/smoke.json

Use --repo-root to load an archived baseline's backend/tests. --live reads only
the selected trial's provider configuration; all work uses disposable databases
and its credential is substituted in memory. A live invocation makes paid calls.
Results contain delivery predicates and hashes, never request/prompt bodies.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Timer
import time
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
QUESTION = '请只解释原题中关键步骤和依据的关系，给我一个可继续讨论的小点。'
ANSWER = '合成原始作答'
REPLY = '先说明关键步骤，再核对每一步的依据。'


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def safe_name(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,127}', value) else None


def api(client, method, path, data=None):
    response = client.request(method, path, json=data)
    if not response.is_success:
        # HTTP errors may contain source text or provider diagnostics.
        raise RuntimeError(f'fixture_http_{response.status_code}')
    return response.json()


def run(args):
    repo = args.repo_root.resolve()
    for path in (repo / 'backend', repo / 'backend/tests', repo / 'experiments/harness-headless/evaluation'):
        if not path.is_dir():
            raise RuntimeError('missing_source_directory')
    sys.path[:0] = [str(repo / 'backend'), str(repo / 'backend/tests'),
                    str(repo / 'experiments/harness-headless/evaluation')]
    import httpx
    from fastapi.testclient import TestClient
    from app.credentials import CredentialStore
    from app.dependencies import current_identity
    from app.main import create_app
    from conftest import build_settings
    from test_learning_verifications import CHALLENGE, PASS, IDENTITY, create_context

    if args.live and args.desktop_trial is None:
        raise RuntimeError('live_requires_desktop_trial')
    if not args.live and args.desktop_trial is not None:
        raise RuntimeError('desktop_trial_requires_live')
    if args.node is not None and not args.node.is_file():
        raise RuntimeError('missing_harness_node')
    bridge_ready = None
    node_version = None
    if args.node is not None:
        bridge = repo / 'experiments/harness-headless/bridge.mjs'
        try:
            ready = subprocess.run([str(args.node), str(bridge)], input=b'', capture_output=True, timeout=15)
            size = int.from_bytes(ready.stdout[:4], 'big')
            event = json.loads(ready.stdout[4:4 + size])
            bridge_ready = ready.returncode == 0 and event == {'op': 'ready', 'protocol': 1}
            node_version = subprocess.run([str(args.node), '--version'], capture_output=True,
                                          text=True, check=True, timeout=5).stdout.strip()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise RuntimeError('harness_bridge_prerequisite_unavailable') from None
        if not bridge_ready:
            raise RuntimeError('harness_bridge_prerequisite_unavailable')
    config = None
    if args.live:
        from trial_provider import default_provider
        config = default_provider(args.desktop_trial)

    class FixtureCredentials(CredentialStore):
        def get(self, key):
            stored = super().get(key)
            if config is not None and key.startswith('provider:') and stored == 'fixture-reference':
                return config.api_key
            return stored

    phase = 'fixture'
    fixture_responses = [CHALLENGE, PASS]

    def scripted(request):
        payload = json.loads(request.content)
        if phase == 'fixture':
            if not fixture_responses:
                raise RuntimeError('unexpected_fixture_request')
            return httpx.Response(200, json={'choices': [{'message': {'content': fixture_responses.pop(0)},
                                                          'finish_reason': 'stop'}]})
        if not payload.get('stream'):
            return httpx.Response(200, json={'choices': [{'message': {'content': '{"history_query":null}'},
                                                          'finish_reason': 'stop'}]})
        context = next((m.get('content') for m in reversed(payload.get('messages', []))
                        if str(m.get('content', '')).startswith('Nautilus 本轮执行上下文')), None)
        context = json.loads(context.split('\n', 1)[1]) if context else None
        proposal = dict(step=REPLY, attempt=None, mode=None, help=None, practice=None,
                        project=None, adaptation=None, learning=None)
        raw = REPLY
        if context and context.get('output_format') == 'json':
            raw = json.dumps(dict(reply=REPLY, teaching=proposal, token=context['token']), ensure_ascii=False)
        elif context and context.get('opening'):
            raw += '\n' + context['opening'] + json.dumps(proposal, ensure_ascii=False) + context['closing']
        frame = {'choices': [{'delta': {'content': raw}, 'finish_reason': 'stop'}]}
        return httpx.Response(200, text='data: ' + json.dumps(frame, ensure_ascii=False) + '\n\ndata: [DONE]\n\n')

    wire = []
    original_send = httpx.AsyncClient.send
    source_question = json.loads(CHALLENGE)['questions'][0]['prompt']

    async def observe(client, request, *pos, **kwargs):
        if phase == 'discussion' and request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = None
            if isinstance(body, dict) and ('messages' in body or 'contents' in body or 'input' in body):
                # Inspect in memory; preserve no serialized request or endpoint.
                text = json.dumps(body, ensure_ascii=False)
                tools = body.get('tools') or []
                names = [safe_name((tool.get('function') or tool).get('name'))
                         for tool in tools if isinstance(tool, dict)]
                streaming = bool(body.get('stream')) or 'streamGenerateContent' in request.url.path
                response_format = body.get('response_format')
                wire.append(dict(stream=streaming, wire_bytes=len(request.content),
                    has_frozen_question=source_question in text, has_submitted_answer=ANSWER in text,
                    has_current_question=QUESTION in text, tool_names=sorted({n for n in names if n}),
                    tool_count=len(tools), unnamed_or_unsafe_tools=sum(n is None for n in names),
                    response_format_type=response_format.get('type') if isinstance(response_format, dict) else None))
        return await original_send(client, request, *pos, **kwargs)

    files = ['backend/app/main.py', 'backend/app/question_discussion.py',
             'backend/app/teaching_runtime.py', 'backend/app/providers.py']
    if args.node is not None:
        files.extend(['experiments/harness-headless/bridge.mjs', 'experiments/harness-headless/package-lock.json'])
    result = dict(case_id='H4-discussion-submitted-q1-v1', mode='live' if args.live else 'scripted',
        started_at=datetime.now(timezone.utc).isoformat(), source_ref=args.source_ref,
        source_file_sha256={name: hashlib.sha256((repo / name).read_bytes()).hexdigest() for name in files},
        evaluator_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        fixture_sha256=digest(dict(challenge=json.loads(CHALLENGE), evaluation=json.loads(PASS),
                                   answer=ANSWER, question=QUESTION)),
        conditions=dict(disposable_database=True, fixture_generation='scripted_HTTP_start_submit_evaluate',
            structured_fixture_override=args.structured, harness_node_configured=args.node is not None,
            bridge_prerequisite_ready=bridge_ready, node_version=node_version,
            search='off', materials='none', timeout_seconds=args.timeout,
            wall_limit_seconds=args.wall_limit, credential_lookup='in_memory_substitution',
            paid_call=args.live), cost=None, cost_status='unknown', prompt_bodies_saved=False)

    with TemporaryDirectory(prefix='nautilus-discussion-eval-') as root:
        settings = replace(build_settings(Path(root)), harness_node=args.node)
        app = create_app(settings, provider_transport=httpx.MockTransport(scripted),
                         credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            result['conditions']['app_harness_configured'] = app.state.ai_runs.harness is not None
            # Existing fixture helper owns these synthetic records. No real learner is loaded.
            for database in (app.state.database, app.state.learning.database):
                with database.transaction() as c:
                    c.execute('''INSERT INTO local_identity
                        (id,device_id,display_name,timezone,created_at,updated_at) VALUES (?,?,?,?,?,?)''',
                        (IDENTITY['id'], IDENTITY['device_id'], IDENTITY['display_name'],
                         IDENTITY['timezone'], IDENTITY['created_at'], IDENTITY['created_at']))
            app.dependency_overrides[current_identity] = lambda: IDENTITY
            api(client, 'POST', '/api/auth/authorize', {'access_token': app.state.auth.runtime_access_token})
            app.state.ai_runs.suggestions = None
            app.state.discussions.suggestions = None

            def configure(url, model, protocol):
                return api(client, 'PUT', '/api/ai/provider', dict(display_name='Synthetic discussion evaluation',
                    model=model, base_url=url, api_protocol=protocol, api_key='fixture-reference',
                    request_timeout_seconds=args.timeout, enabled=True))

            configure('https://fixture.invalid/v1', 'synthetic-discussion', 'openai_compatible')
            db = app.state.learning.database
            context = create_context(db, key='h4-discussion-eval')
            verification = api(client, 'POST', '/api/learning/verifications',
                               dict(**context, mode='ai_challenge', request_key='fixture-start'))
            vid = verification['id']
            submitted = api(client, 'POST', f'/api/learning/verifications/{vid}/submit',
                            dict(responses={'q1': ANSWER}, request_key='fixture-submit', evidence_condition='independent'))
            sid = submitted['latest_submission_id']
            evaluated = api(client, 'POST', f'/api/learning/verifications/{vid}/evaluate',
                            dict(submission_id=sid, request_key='fixture-evaluate'))
            if fixture_responses or evaluated['evaluation']['status'] != 'succeeded':
                raise RuntimeError('fixture_evaluation_incomplete')
            discussion = api(client, 'POST', f'/api/learning/verifications/{vid}/discussions',
                             dict(submission_id=sid, question_id='q1', request_key='fixture-discussion'))
            did = discussion['id']
            if config is not None:
                configure(config.base_url, config.model, config.provider_kind)
                app.state.verification.transport = None
            if args.structured:
                app.state.conversations.teaching_output = lambda *_args, **_kwargs: {'format': 'json', 'version': 1}

            def formal_rows():
                return {table: [dict(row) for row in db.fetchall('SELECT * FROM ' + table)] for table in (
                    'learning_verification', 'learning_verification_submission', 'learning_verification_evaluation',
                    'learning_action', 'learning_delegation', 'learning_session', 'learning_event', 'learning_evidence_event')}

            before = formal_rows()
            original_detail = api(client, 'GET', f'/api/learning/verifications/{vid}')
            timed_out = Event()
            start = time.monotonic()
            phase = 'discussion'
            with patch.object(httpx.AsyncClient, 'send', observe):
                accepted = api(client, 'POST', f'/api/learning/discussions/{did}/messages',
                               dict(content=QUESTION, request_key='discussion-question', search={'mode': 'off'}))
                tid = accepted['turns'][-1]['id']
                def cancel():
                    timed_out.set()
                    client.post(f'/api/learning/discussions/{did}/turns/{tid}/cancel')
                timer = Timer(max(0, args.wall_limit - (time.monotonic() - start)), cancel)
                timer.start()
                try:
                    stream = client.get(f'/api/learning/discussions/{did}/turns/{tid}/stream')
                    stream.raise_for_status()
                finally:
                    timer.cancel()
                    timer.join()
            wall = round(time.monotonic() - start, 3)
            phase = 'finished'
            final = api(client, 'GET', f'/api/learning/discussions/{did}')['turns'][-1]
            snapshot = json.loads(db.fetchone('SELECT provider_snapshot_json FROM learning_discussion_turn WHERE id=?', (tid,))[0])
            attempt_id = snapshot.get('attempt_id')
            journal = db.fetchone('SELECT * FROM learning_harness_run WHERE id=?', (attempt_id,))
            after = formal_rows()
            detail = api(client, 'GET', f'/api/learning/verifications/{vid}')
            detail_fields = lambda value: {k: v for k, v in value.items() if k not in {'discussions', 'purge_discussion_count'}}
            public_teaching = final.get('teaching') or {}
            current = public_teaching.get('current') or {}
            step = current.get('step')
            reply = final.get('assistant_content') or ''
            trace = final.get('generation_trace') or {}
            tools = [dict(name=safe_name(part.get('name')), status=part.get('status'),
                          duration_ms=part.get('duration_ms')) for part in trace.get('parts', []) if part.get('type') == 'tool']
            delivery = [item for item in wire if item['stream']]
            usage = {'input_tokens': None, 'output_tokens': None, 'cached_tokens': None,
                     **(trace.get('usage') or {})}
            reported_tokens = any(type(usage.get(field)) is int for field in ('input_tokens', 'output_tokens'))
            result.update(model=snapshot.get('model'), protocol=snapshot.get('provider_kind'),
                executor=snapshot.get('executor', {'kind': 'legacy'}), main_wall_seconds=wall,
                status=final['status'], reason=final.get('reason'), timed_out=timed_out.is_set(),
                has_visible_answer=bool(reply.strip()), visible_answer_chars=len(reply),
                visible_answer_sha256=digest(reply), scripted_answer_matches=reply == REPLY if not args.live else None,
                stream_done='event: done' in stream.text,
                wire_requests=wire, answer_requests=len(delivery),
                frozen_question_reached_answer_model=any(item['has_frozen_question'] for item in delivery),
                submitted_answer_reached_answer_model=any(item['has_submitted_answer'] for item in delivery),
                teaching=dict(output=snapshot.get('teaching', {}).get('output'),
                    status=public_teaching.get('status'), mode=current.get('mode'),
                    not_applied_reason=snapshot.get('teaching', {}).get('not_applied_reason'),
                    has_result='result' in snapshot.get('teaching', {}),
                    step=None if step is None else dict(source_answer_matches=step.get('source_answer_id') == tid,
                        start=step.get('start'), end=step.get('end'), text_sha256=digest(step.get('text'))),
                    learning_observation_count=len(public_teaching.get('learning_observations') or []),
                    learning_position_present=bool(snapshot.get('learning_position'))),
                formal_rows_unchanged={table: before[table] == after[table] for table in before},
                formal_detail_unchanged=detail_fields(original_detail) == detail_fields(detail),
                original_submission_retained=detail['content']['responses']['q1'] == ANSWER,
                original_evaluation_retained=detail['result'] == original_detail['result'],
                tool_events=tools, usage=usage, elapsed_ms=trace.get('elapsed_ms'),
                usage_source=('provider_reported' if reported_tokens else 'not_reported') if args.live else 'scripted_provider_no_usage_reported',
                journal_row=journal is not None,
                journal_expected_scope_kind='discussion',
                journal_scope_kind=journal['scope_kind'] if journal else None,
                journal_attempt_id_matches=journal['id'] == attempt_id if journal else None,
                journal_scope_matches=(journal['scope_kind'] == 'discussion' and journal['scope_id'] == did) if journal else None,
                journal_state=journal['state'] if journal else None,
                journal_retired=(journal['header_json'] is None and bool(json.loads(journal['host_state_json']).get('retired'))) if journal else None,
                attempt_id_present=bool(attempt_id),
                tool_names=sorted({item['name'] for item in tools if item['name']}))
            result['smoke_passed'] = (final['status'] == 'succeeded' and bool(reply.strip())
                and result['stream_done'] and not result['timed_out']
                and (args.live or result['scripted_answer_matches'])
                and result['frozen_question_reached_answer_model'] and result['submitted_answer_reached_answer_model']
                and all(result['formal_rows_unchanged'].values()) and result['formal_detail_unchanged']
                and result['original_submission_retained'] and result['original_evaluation_retained']
                and (not args.structured or (public_teaching.get('status') == 'applied'
                    and (args.live or bool(step and step.get('source_answer_id') == tid)))))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo-root', type=Path, default=ROOT)
    parser.add_argument('--source-ref', help='Explicit source label; source file hashes are always recorded')
    parser.add_argument('--live', action='store_true', help='Call the explicitly selected trial provider (may incur fees)')
    parser.add_argument('--desktop-trial', type=Path)
    parser.add_argument('--node', type=Path)
    parser.add_argument('--structured', action='store_true', help='Fixture override: request JSON teaching output without a capability check')
    parser.add_argument('--timeout', type=int, default=120)
    parser.add_argument('--wall-limit', type=float, default=180)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.timeout <= 0 or args.wall_limit <= 0:
        parser.error('timeouts must be positive')
    result = run(args)
    serialized = json.dumps(result, ensure_ascii=False, indent=2) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized)
    print(serialized, end='')
    return 0 if result['smoke_passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
