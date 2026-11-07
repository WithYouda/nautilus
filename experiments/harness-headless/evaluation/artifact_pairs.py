"""Execute the preregistered App pairs, retaining an append-only record of each first attempt."""
import argparse
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from n06_app import HERE, ROOT, run
from trial_provider import default_provider

PLAN = HERE/'artifact-pairs.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(plan, directory):
    config = default_provider(directory)
    if (config.model,config.provider_kind) != (plan['model'],plan['protocol']):
        raise ValueError('Frozen provider route changed')
    paths = ['backend/app','frontend/src','frontend/scripts/artifact-check','experiments/harness-headless/bridge.mjs']
    subprocess.run(['git','diff','--quiet',plan['product_commit'],'--',*paths],cwd=ROOT,check=True)
    for case in plan['cases'].values():
        path = HERE/case['suite']
        suite = json.loads(path.read_text())
        if digest(path.read_bytes())!=case['suite_sha256'] or digest(suite['task'].encode())!=case['task_sha256']:
            raise ValueError('Frozen task changed')
        if digest((ROOT/suite['fixture']).read_text().strip().encode())!=case['fixture_sha256']:
            raise ValueError('Frozen parent changed')
        for module, expected in case['grader_files'].items():
            if digest((ROOT/'frontend/scripts/artifact-check'/module).read_bytes())!=expected:
                raise ValueError('Frozen grader changed')
    return config


@contextmanager
def observe(provider_url, requests):
    send = httpx.AsyncClient.send
    def size(value):
        return len(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode())
    async def record(client, request, *args, **kwargs):
        if request.url.host==httpx.URL(provider_url).host and request.url.path.endswith('/chat/completions'):
            payload = json.loads(request.content)
            if payload.get('stream'):
                messages = payload.get('messages',[])
                requests.append({'wire_bytes':len(request.content),'tools_bytes':size(payload.get('tools',[])),
                    'role_bytes':{role:sum(size(m) for m in messages if m.get('role')==role)
                                  for role in ('system','user','assistant','tool')}})
        return await send(client,request,*args,**kwargs)
    with patch.object(httpx.AsyncClient,'send',record):
        yield


def main(args):
    plan = json.loads(args.plan.read_text())
    config = verify(plan,args.desktop_trial)
    fingerprint = digest(args.plan.read_bytes())
    args.output.mkdir(parents=True,exist_ok=True)
    target = args.output/'trials.jsonl'
    # Refuse to append a second attempt to an old cohort.
    with target.open('x',buffering=1) as log:
        consecutive_failures = 0
        for slot,item in enumerate(plan['schedule'],1):
            case = plan['cases'][item['case']]
            wire = []
            start = time.monotonic()
            try:
                with observe(config.base_url,wire):
                    row = run(SimpleNamespace(case=item['case'],product=item['product'],node=args.node,
                        desktop_trial=args.desktop_trial,artifacts=args.output/'candidates',grader_contract=case['grader'],
                        adapter_version=plan.get('adapter_version')))
            except Exception as error:
                row = {'product':item['product'],'case_id':item['case'],'reward':0,'failure':'evaluation_exception',
                       'error_type':type(error).__name__,'attempt_wall_seconds':round(time.monotonic()-start,3)}
            row.update(slot=slot,replicate=item['pair'],plan_sha256=fingerprint,wire=wire)
            log.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
            print(slot,item['case'],item['product'],row['reward'],row.get('main_wall_seconds'),flush=True)
            if row.get('model',config.model)!=plan['model'] or row.get('protocol',config.provider_kind)!=plan['protocol']:
                raise RuntimeError('Provider changed during study')
            if plan.get('adapter_version') and row.get('executor') and row.get('adapter_version') != plan['adapter_version']:
                raise RuntimeError('Wrong execution contract')
            infrastructure = row.get('failure') in {'evaluation_exception','provider_network','network_error','timeout'}
            consecutive_failures = consecutive_failures+1 if infrastructure else 0
            if consecutive_failures >= 2:
                print('Stopping after consecutive infrastructure failures',flush=True)
                break


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, default=PLAN)
    parser.add_argument('--desktop-trial',required=True,type=Path)
    parser.add_argument('--node',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    main(parser.parse_args())
