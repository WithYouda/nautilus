"""Send one synthetic plan question through the normal coach API with the configured trial model."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.coach_conversation import CoachStream
import httpx
from app.credentials import CredentialStore
from app.main import create_app
from conftest import build_settings
from test_plan_organization import plan,task
from n06_app import api,configure,send
from trial_provider import default_provider


def run(args):
    config = default_provider(args.desktop_trial)
    class FixtureCredentials(CredentialStore):
        def get(self, key):
            stored = super().get(key)
            return config.api_key if key.startswith('provider:') and stored=='fixture-reference' else stored

    requests = []
    shapes = []
    filter_reply = CoachStream.filter
    async def observe_reply(decoder, stream):
        raw = []
        async def observed():
            async for chunk in stream:
                if chunk.kind=='content': raw.append(chunk.text)
                yield chunk
        async for chunk in filter_reply(decoder,observed()):
            yield chunk
        if decoder.decoder:
            shape = {'decode_error':decoder.decoder.reason,'raw_chars':sum(map(len,raw))}
            try:
                body = json.loads(''.join(raw))
            except ValueError:
                shape['valid_json'] = False
            else:
                shape.update(valid_json=True,fields=list(body) if isinstance(body,dict) else [],
                    reply_type=type(body.get('reply')).__name__ if isinstance(body,dict) else None)
            shapes.append(shape)
    send_request = httpx.AsyncClient.send
    async def observe(client, request, *pos, **kwargs):
        if request.url.host == httpx.URL(config.base_url).host and request.url.path.endswith('/chat/completions'):
            body = json.loads(request.content)
            if body.get('stream'):
                requests.append({'tools':len(body.get('tools',[])), 'response_format':body.get('response_format'),
                                 'wire_bytes':len(request.content)})
        return await send_request(client,request,*pos,**kwargs)

    with TemporaryDirectory(prefix='nautilus-coach-live-') as root:
        app = create_app(replace(build_settings(Path(root)),harness_node=args.node),
                         credential_store_factory=FixtureCredentials)
        with TestClient(app) as client:
            configure(client,config.base_url,config.model,config.provider_kind,120)
            organized = plan(client,title='合成计划：练习一次整数加法')
            task(client,organized)
            coach = api(client,'POST','/api/learning/coach/conversations',{'request_key':'coach-open'})['conversation']['id']
            db = app.state.learning.database
            def counts():
                return {table:db.fetchone('SELECT count(*) FROM '+table)[0] for table in
                        ('learning_action','learning_event','learning_evidence_event')}
            if args.structured:
                app.state.conversations.teaching_output = lambda *args, **kwargs: {'format':'json'}
            before = counts()
            start = time.monotonic()
            with patch.object(httpx.AsyncClient,'send',observe), patch.object(CoachStream,'filter',observe_reply):
                run_row, answer, _ = send(client,coach,{'content':'我有十分钟，想练习加法。请给我一个能从当前计划开始的小步骤。',
                    'client_message_id':'coach-live'},180)
            wall = round(time.monotonic()-start,3)
            run_id = run_row['id']
            stored = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(run_id,))
            snap = json.loads(stored['config_snapshot_json'])
            record = db.fetchone('SELECT state,header_json,host_state_json,source_refs_json FROM learning_harness_run WHERE id=?',(run_id,))
            meta = answer.get('coach') or {}
            allowed = {a['id'] for a in snap['coach']['inputs']['actions']}
            return {'model':config.model,'protocol':config.provider_kind,'main_wall_seconds':wall,
                    'status':stored['status'],'error_kind':stored['error_kind'],'executor':snap['executor'],
                    'coach_format':snap['coach']['output'],'has_reply':bool(answer['content'].strip()),
                    'reply_contains_envelope_token':snap['coach']['token'] in answer['content'],
                    'action_count':len(meta.get('actions',[])),
                    'actions_allowed':all(a['id'] in allowed for a in meta.get('actions',[])),
                    'learning_counts_unchanged':before==counts(),'requests':requests,
                    'usage':(answer.get('generation_trace') or {}).get('usage'),
                    'journal_state':record['state'] if record else None,
                    'host_reference_released':app.state.ai_runs._runs[run_id].harness_journal is None,
                    'structured_fixture_requested':args.structured,'envelope_observations':shapes,
                    'retired':bool(record and record['header_json'] is None and json.loads(record['host_state_json']).get('retired')),
                    'source_kinds':sorted({s['kind'] for s in json.loads(record['source_refs_json'])}) if record else []}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--structured',action='store_true')
    parser.add_argument('--node',required=True,type=Path)
    parser.add_argument('--desktop-trial',required=True,type=Path)
    print(json.dumps(run(parser.parse_args()),ensure_ascii=False,indent=2))
