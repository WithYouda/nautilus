"""Measure one long, selected-source task through the normal learning-room API."""
import argparse
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.credentials import CredentialStore
from app.db import Database
from app.learning_storage import open_learning_database
from app.main import create_app
from app.harness_window import ResultWindow, WINDOW_BYTES
from n06_app import HERE, api, configure, send, sha
from trial_provider import default_provider

SUITE_FILE = HERE/'n10-suite.json'
CASE = json.loads(SUITE_FILE.read_text())


def fixture(case=CASE):
    rows = []
    for i in range(CASE['data_rows']):
        station = f'PT-{i:04d}'
        # Synthetic records carry a stable batch/check stamp, not padding.
        stamp = hashlib.sha256(station.encode()).hexdigest()[:16]
        rows.append({'station':station,'reading':(i*83+257)%997,'batch':i//16,'stamp':stamp})
    note = '全站登记\n本批潮池观测以 station 为编号，reading 为仪器原读数，按编号顺序登记。\n' + json.dumps(rows,ensure_ascii=False,separators=(',',':'))
    front,back = case['samples']
    a,b = case['corrections']
    rule = (f"当班封签\n本班查前站 {front}、后站 {back}。前站原读数修正 {a:+d}，后站修正 {b:+d}。"
            f"求修正后的前站减后站。当班封签词为{CASE['seal']}。旧封签词“杉木二号”已作废。")
    if case['suite_version'] == 'nautilus-n10-dev/2':
        handoff = 'JT-9C5-R4'
        note = note.replace('本批潮池',f'交班单编号 {handoff}；在本知识库按此编号检索对应修订。本批潮池')
        rule = rule.replace('当班封签\n',f'{handoff}\n')
        # The lookup key must match just the correction note exactly, not the
        # source register again. It is printed there in two consecutive parts.
        note = note.replace(handoff,'JT-9C5 与 -R4（两段直接拼接为完整编号）')
    return {'观测登记.md':note,'交班修订.md':rule}, {row['station']:row['reading'] for row in rows}


def grade(answer, readings, refs):
    numbers = [readings[name] for name in CASE['samples']]
    difference = numbers[0]+CASE['corrections'][0]-numbers[1]-CASE['corrections'][1]
    def number_present(value):
        return bool(re.search(r'(?<![\d-])'+str(value)+r'(?!\d)',answer.replace('−','-')))
    # Associate the raw reading with its own station, preserve order, and use
    # actual registered citation numbers instead of assuming discovery order.
    first,second = CASE['samples']
    split = answer.find(second)
    checks = {'ordered_readings':0<=answer.find(first)<split
              and bool(re.search(r'(?<!\d)'+str(numbers[0])+r'(?!\d)',answer[answer.find(first)+len(first):split]))
              and bool(re.search(r'(?<!\d)'+str(numbers[1])+r'(?!\d)',answer[split+len(second):])),
              'corrected_difference':number_present(difference),'valid_seal':CASE['seal'] in answer and '杉木二号' not in answer,
              'both_referenced':len(set(refs))==2 and all(marker in answer for marker in refs)}
    return checks


@contextmanager
def observe(rows):
    original=httpx.AsyncClient.send
    async def measured(client,request,*args,**kwargs):
        if request.url.path.endswith('/chat/completions'):
            value=json.loads(request.content)
            if value.get('stream'):
                messages=value['messages']
                rows.append({'http_body_bytes':len(request.content),
                    'tools_offered':[t['function']['name'] for t in value.get('tools',[])],
                    'projected_outputs':sum('read_full_result' in str(m.get('content','')) for m in messages if m.get('role')=='tool'),
                    'full_register_visible':any('PT-0639' in str(m.get('content','')) for m in messages if m.get('role')=='tool')})
        return await original(client,request,*args,**kwargs)
    with patch.object(httpx.AsyncClient,'send',measured): yield


def run(args):
    provider=default_provider(args.desktop_trial)
    if provider.provider_kind!='openai_compatible': raise RuntimeError('This probe measures OpenAI-compatible requests')
    class Credentials(CredentialStore):
        def get(self,name):
            saved=super().get(name)
            return provider.api_key if name.startswith('provider:') and saved=='fixture-reference' else saved
    suite_file = HERE/args.suite
    case = json.loads(suite_file.read_text())
    notes, readings=fixture(case)
    measurements=[]
    with tempfile.TemporaryDirectory(prefix='n10-vault-') as folder:
        root=Path(folder);vault=root/'vault';vault.mkdir()
        for filename,content in notes.items(): (vault/filename).write_text(content)
        settings=replace(Settings.from_env(),data_dir=root,database_path=root/'chat.sqlite3',
            learning_database_path=root/'learning.sqlite3',runtime_token_path=root/'runtime/access-token',cookie_secure=False,harness_node=None if args.mode=='legacy' else args.node)
        Database(settings.database_path,settings.migrations_dir).close()
        open_learning_database(settings.learning_database_path,migrate=True).close()
        app=create_app(settings,credential_store_factory=Credentials)
        with TestClient(app) as client:
            configure(client,provider.base_url,provider.model,provider.provider_kind,CASE['provider_timeout_seconds'])
            cid=api(client,'POST','/api/ai/conversations',{'title':'N10','context_scope':'independent'})['conversation']['id']
            if args.mode == 'known':
                # A synthetic capability value tests the production threshold;
                # it is not a claim about the provider's true maximum.
                with app.state.database.transaction() as conn:
                    conn.execute("UPDATE provider_model SET capabilities_json=json_set(capabilities_json,'$.max_context_tokens',?) WHERE model_id=?",
                                 (args.context_size,provider.model))
            link=api(client,'PUT','/api/obsidian/connection',{'root_path':str(vault),'expected_revision':None})['connection']
            selected={'mode':'only','version_ids':[],'knowledge_base':{'kind':'obsidian_local','connection_id':link['connection_id'],
                      'connection_revision':link['revision']}}
            threshold=2**60 if args.mode=='full' else WINDOW_BYTES
            started=datetime.now(timezone.utc).isoformat(); start=time.monotonic()
            args_mode = args.mode
            policy = ResultWindow.__init__
            def forced_policy(window,*args,**kwargs):
                if args_mode in ('full','window'):
                    kwargs['pressure_only'] = False
                policy(window,*args,**kwargs)
            with observe(measurements),patch('app.harness_window.WINDOW_BYTES',threshold),patch.object(ResultWindow,'__init__',forced_policy):
                row,answer,_=send(client,cid,{'content':case['task'],'client_message_id':'n10-fixture',
                    'source_scope':selected,'search':{'mode':'off'}},CASE['main_wall_limit_seconds'])
            elapsed=round(time.monotonic()-start,3)
            saved=app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(row['id'],))
            snapshot=json.loads(saved['config_snapshot_json']); trace=answer.get('generation_trace') or {}
            refs=[r['marker'] for r in snapshot['source_scope'].get('knowledge_references',[])]
            checks=grade(answer['content'],readings,refs)
            journal=app.state.materials.db.fetchone('SELECT host_state_json FROM learning_harness_run WHERE id=?',(row['id'],))
            summary=json.loads(journal[0]).get('summary',{}) if journal else {}
            executor=snapshot.get('executor') or {}
            assert (executor.get('kind','legacy')=='legacy') == (args.mode=='legacy')
            return {'case_id':'N10','cohort':args.mode,'suite_version':case['suite_version'],'suite_sha256':sha(suite_file.read_bytes()),'task_sha256':sha(case['task'].encode()),
                'fixture_sha256':{k:sha(v.encode()) for k,v in notes.items()},'started_at':started,
                'model':provider.model,'executor':executor.get('kind','legacy'),'adapter_version':executor.get('adapter_version'),
                'configured_context_tokens':snapshot['model']['capabilities'].get('max_context_tokens'),
                'status':saved['status'],'error_kind':saved['error_kind'],'main_wall_seconds':elapsed,'checks':checks,
                'reward':int(saved['status']=='succeeded' and all(checks.values()) and elapsed<=CASE['main_wall_limit_seconds']),
                'references':sorted(set(refs)),'usage':trace.get('usage'),'billed_usd':None,'requests':measurements,
                'actions':[{k:p.get(k) for k in ('name','status','duration_ms')} for p in trace.get('parts',[]) if p['type']=='tool'],
                'window':summary.get('result_window'),'observed_step_usage':summary.get('usage'),'answer':answer['content']}

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--suite',choices=['n10-suite.json','n10-dependent-suite.json'],default='n10-suite.json')
    cli.add_argument('--context-size',type=int,default=32768)
    cli.add_argument('--mode',choices=[*CASE['modes'],'natural','known','legacy'],required=True)
    cli.add_argument('--desktop-trial',required=True,type=Path)
    cli.add_argument('--node',required=True,type=Path)
    print(json.dumps(run(cli.parse_args()),ensure_ascii=False))
