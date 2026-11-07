"""One real learning-room run for dependent public lookup and error recovery."""
import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile
import time
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.db import Database
from app.harness_journal import HarnessJournal
from app.learning_storage import open_learning_database
from app.search_runtime import SearchToolset
from n06_app import HERE, api, configure, send, sha
from n11_app import host, settings

SUITE = HERE / 'n03-n04-suite.json'
CASE = json.loads(SUITE.read_text())


def grade(content, status, sources_saved, steps, calls, receipts, model_steps):
    sources = CASE['sources']
    def line_for(source, date, category):
        return next((i for i,line in enumerate(content.splitlines()) if source['url'].rstrip('/') in line
                     and re.search(date,line,re.I) and re.search(category,line,re.I)),None)
    old = line_for(sources[1],r'2014\s*(?:年|[-/.])\s*0?6|June\s+2014',r'Experimental|实验')
    new = line_for(sources[0],r'2015\s*(?:年|[-/.])\s*0?4|April\s+2015',r'Standards? Track|Proposed Standard|标准轨|提议标准|拟议标准')
    error_id = steps[0]['call_id'] if steps else None
    first = calls[0] if calls else None
    recovered = first and first['http'] == 503 and 1 < len(calls) <= CASE['search_budget'] and any(
        c['action']=='/search' and '7538' in c['returned'] and c['query'] != first['query']
        and c['model_step'] > first['model_step'] and error_id in model_steps[c['model_step']-1]['prior_errors']
        for c in calls[1:])
    first_source = next((c for c in calls if c['returned']), None)
    followed = first_source and first_source['returned'] == ['7538'] and any(
        c['action']=='/search' and '7238' in c['query'] and '7238' in c['returned']
        and c['model_step'] > first_source['model_step'] for c in calls)
    checks = {'completed':status=='succeeded',
        'correct_cited_comparison':old is not None and new is not None and old < new,
        'sources_saved':sources_saved,
        'dependent_lookups':bool(followed),
        'failure_reached_core_and_model':bool(steps and steps[0]['status']=='failed' and
             {'id':error_id,'failed':True} in receipts and any(error_id in m['prior_errors'] for m in model_steps)),
        'bounded_reformulation':bool(recovered)}
    case_scores = {'N03':int(all(checks[k] for k in ('completed','correct_cited_comparison','sources_saved','dependent_lookups'))),
                   'N04':int(all(checks[k] for k in ('completed','correct_cited_comparison','sources_saved',
                                                    'failure_reached_core_and_model','bounded_reformulation')))}
    return checks, case_scores


def grade_erratum(answer, status, sources, steps, calls):
    first = next((c for c in calls if c['returned']), None)
    origin = next((r for r in steps if r['action'] == 'search' and r['status'] == 'succeeded'), {})
    origins = {}
    for row in steps:
        for call in calls:
            if (row['model_step'] == call['model_step'] and call['http'] == 200 and row['status'] == 'succeeded'
                    and (row['query'] if row['action'] == 'search' else row.get('url')) == call['query']
                    and '8259' in call['returned']):
                index = call['returned'].index('8259') + 1
                origins[f"{row['request_ref']}/{index}"] = row['model_step']
    followup = next((r for r in steps if r.get('based_on') in origins
                     and r['model_step'] > origins[r['based_on']] and '7600' in (r.get('source_term') or '')
                     and r['status'] == 'succeeded' and r['action'] == 'search' and '7600' in r['query']), None)
    checks = {
        'completed':status == 'succeeded',
        'source_and_notice_in_response':all(s['url'].rstrip('/') in answer for s in sources),
        'correct_id_and_date':'7600' in answer and bool(re.search(
            r'2026\s*(?:年|[-/.])\s*0?5\s*(?:月|[-/.])\s*28|28\s+May\s+2026|May\s+28,?\s+2026',answer,re.I)),
        'first_verified_source':bool(first and first['returned'] == ['8259'] and first['model_step'] == origin.get('model_step')),
        'later_query_bound_to_source':bool(followup and followup['model_step'] > origin['model_step']
            and any(c['model_step'] == followup['model_step'] and c['query'] == followup['query']
                    and '7600' in c['returned'] for c in calls)),
        'local_fields_stayed_local':all(not c['local_fields_sent'] for c in calls),
    }
    return checks, {'N03':int(all(checks.values()))}


def run(args):
    dependent = args.suite == 'n03-erratum-suite.json'
    suite = HERE / args.suite
    case = json.loads(suite.read_text())
    sources = case['sources']
    calls, receipts, model_steps = [], [], []
    aux_requests = 0
    model_send = httpx.AsyncClient.send
    append = HarnessJournal.append

    def capture_receipts(journal, token, events):
        append(journal, token, events)
        for event in events:
            if event['type'] == 'tool/result':
                message = event['data']['message']
                receipts.append({'id':message['toolCallId'], 'failed':bool(message.get('isError'))})

    async def observe(client, request, *pos, **kwargs):
        nonlocal aux_requests
        if request.url.path.endswith('/chat/completions'):
            body = json.loads(request.content)
            if body.get('stream') and any(m.get('content') == case['task'] for m in body['messages']):
                messages = body['messages']
                model_steps.append({'prior_errors':[m['tool_call_id'] for m in messages if m.get('role') == 'tool'
                                     and m['content'].startswith('Error: ')],
                                    'tools_offered':[t['function']['name'] for t in body.get('tools',[])]})
            else:
                aux_requests += 1
        return await model_send(client, request, *pos, **kwargs)

    def search_response(request):
        body = json.loads(request.content)
        assert request.url.host == 'api.tavily.com'
        if request.url.path == '/search':
            query = body['query']
            matches = [s for s in sources if s['number'] in query]
            if not dependent and not matches and '308' in query:
                matches = sources[:1]
            results = [{'title':s['title'],'url':s['url'],'content':s['excerpt']} for s in matches]
            payload = {'results':results}
        elif request.url.path == '/extract':
            query = ' '.join(body['urls'])
            matches = [s for s in sources if s['url'] in body['urls']]
            payload = {'results':[{'url':s['url'],'raw_content':s['excerpt']} for s in matches]}
        else:
            raise ValueError('unexpected search endpoint')
        status = 503 if not dependent and not calls else 200
        local_fields = bool({'source_ref','source_term'} & body.keys() or re.search(
            r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}:\d+', json.dumps(body)))
        calls.append({'action':request.url.path,'query':query,'model_step':len(model_steps),'http':status,
                      'local_fields_sent':local_fields,
                      'returned':[s['number'] for s in matches] if status == 200 else []})
        return httpx.Response(status,json=payload if status == 200 else {})

    with tempfile.TemporaryDirectory(prefix='nautilus-public-search-') as directory:
        root = Path(directory)
        config = settings(root,args.node)
        Database(config.database_path,config.migrations_dir).close()
        open_learning_database(config.learning_database_path,migrate=True).close()
        app, provider = host(args,root)
        with TestClient(app) as client:
            configure(client,provider.base_url,provider.model,provider.provider_kind,case['wall_seconds'])
            app.state.search.transport = httpx.MockTransport(search_response)
            previous = api(client,'GET','/api/search/settings')
            service = {'id':'public-rfc','kind':'tavily','name':'RFC fixture','options':{'depth':'basic'},
                       'secret_updates':{'api_key':'fixture'}}
            api(client,'PUT','/api/search/settings',{'revision':previous['revision'],'services':[service],
                'selected_service_id':service['id'],'result_size':3,'timeout_seconds':10,'max_requests':case['search_budget']})
            cid = api(client,'POST','/api/ai/conversations',{'title':'RFC 查证','context_scope':'independent'})['conversation']['id']
            start = time.monotonic()
            # Reproduce the first probe's advertised reader using the same executor and tool budgets.
            offer_tools = SearchToolset.available_tools
            reader_policy = (patch.object(SearchToolset,'available_tools',
                             lambda tools, **_:offer_tools(tools)) if args.initial_reader else nullcontext())
            with reader_policy, patch.object(httpx.AsyncClient,'send',observe), patch.object(HarnessJournal,'append',capture_receipts):
                row, answer, _ = send(client,cid,{'client_message_id':'public-search','content':case['task'],
                    'search':{'mode':'external','service_id':service['id']}},case['wall_seconds'])
            elapsed = round(time.monotonic()-start,3)
            db_run = app.state.database.fetchone('SELECT status,error_kind,config_snapshot_json FROM ai_run WHERE id=?',(row['id'],))
            snapshot = json.loads(db_run['config_snapshot_json'])
            trace = snapshot.get('search_trace') or {}
            steps = [{k:r.get(k) for k in ('call_id','action','status','query','url','message','model_step',
                    'calls_in_step','request_ref','based_on','source_term','observed_match')} for r in trace.get('requests',[])]
            content = answer['content'] or ''
            saved_urls = [s['url'] for s in trace.get('items',[])]
            sources_saved = all(s['url'] in saved_urls for s in sources)
            if dependent:
                checks, case_scores = grade_erratum(content, db_run['status'], sources, steps, calls)
                checks['sources_saved'] = sources_saved
                case_scores['N03'] = int(all(checks.values()))
            else:
                checks, case_scores = grade(content, db_run['status'], sources_saved, steps, calls, receipts, model_steps)
            return {'cases':case['cases'],'suite_sha256':sha(suite.read_bytes()),'model':provider.model,
                    'initial_reader':args.initial_reader,'case_scores':case_scores,
                    'executor':snapshot['executor']['kind'],'adapter_version':snapshot['executor']['adapter_version'],
                    'status':db_run['status'],'error_kind':db_run['error_kind'],'seconds':elapsed,'model_steps':model_steps,
                    'auxiliary_model_requests':aux_requests,'search_endpoint':calls,'core_receipts':receipts,'saved_requests':steps,
                    'sources':saved_urls,'answer':content,'checks':checks,'reward':int(all(checks.values())),
                    'usage':(answer.get('generation_trace') or {}).get('usage'),'billed_usd':None}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--desktop-trial',type=Path,required=True)
    parser.add_argument('--node',type=Path,required=True)
    parser.add_argument('--suite',default=SUITE.name,choices=[SUITE.name,'n03-erratum-suite.json'])
    parser.add_argument('--initial-reader',action='store_true',help='reproduce the pre-fix first probe')
    args = parser.parse_args()
    args.product = 'nautilus-core'
    print(json.dumps({'started_at':datetime.now(timezone.utc).isoformat(),**run(args)},ensure_ascii=False,indent=2))
