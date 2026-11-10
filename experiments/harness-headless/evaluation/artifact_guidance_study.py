"""Run the four frozen G01 slots; preserve attempted checks and failures without retries."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

from app.artifact_checker import DesktopArtifactChecker
from app.harness_model import HarnessModelSession
from artifact_pairs import verify
from artifact_policy_study import offered_tools
from guidance_controls import terminal_checker
from n06_app import HERE, ROOT, run, sha

PLAN=HERE/'artifact-guidance-study.json'


def preflight(plan, directory, node):
    for path, expected in plan['files'].items():
        if sha((ROOT/path).read_bytes()) != expected:
            raise ValueError('Frozen evaluation file changed: '+path)
    provider=verify(plan,directory)
    if sha(provider.base_url.encode()) != plan['endpoint_sha256']:
        raise ValueError('Frozen endpoint changed')
    return provider,terminal_checker(node)


@contextmanager
def evidence(calls, browsers, artifacts):
    execute=HarnessModelSession.execute_tool
    check=DesktopArtifactChecker.check

    async def tool(session, request):
        if not request['name'].startswith('artifact_'):
            return await execute(session,request)
        args=request['arguments']
        entry={'name':request['name'],'argument_keys':sorted(args),
               'arguments':{k:v for k,v in args.items() if k in ('checks','base_digest','candidate_digest','parent_digest','receipt')}}
        calls.append(entry)
        try:
            result=await execute(session,request)
            entry['failed']='error' in result
            if entry['failed']:
                entry['error']=result['error']
            return result
        except Exception as error:
            entry.update(failed=True,error_type=type(error).__name__)
            raise

    async def browser(checker, request, parent, candidate):
        # Only runtime interaction checks belong here; the hidden final grader is separate.
        if request.get('contract')!='interaction/1':
            return await check(checker,request,parent,candidate)
        code=request['candidate']
        artifacts.mkdir(parents=True,exist_ok=True)
        (artifacts/(sha(code.encode())+'.json')).write_text(code)
        entry={'target':'original' if request.get('inspect_original') else 'candidate',
               'candidate_digest':candidate,'checks':request.get('checks')}
        browsers.append(entry)
        try:
            result=await check(checker,request,parent,candidate)
            entry['verdict']=result
            return result
        except Exception as error:
            entry['error_type']=type(error).__name__
            raise

    with patch.object(HarnessModelSession,'execute_tool',tool), patch.object(DesktopArtifactChecker,'check',browser):
        yield


def main(args):
    plan=json.loads(args.plan.read_text())
    provider,checker=preflight(plan,args.desktop_trial,args.node)
    if args.preflight:
        print(json.dumps({'preflight':'passed','scheduled_slots':len(plan['schedule']),'paid_model_requests':0}))
        return
    args.output.mkdir(parents=True,exist_ok=False)
    fingerprint=sha(args.plan.read_bytes())
    consecutive_infra=0
    experimental_failure=False
    with (args.output/'starts.jsonl').open('x',buffering=1) as starts, (args.output/'trials.jsonl').open('x',buffering=1) as trials:
        for slot,item in enumerate(plan['schedule'],1):
            case=plan['cases'][item['case']]
            descriptor={**item,'slot':slot,'plan_sha256':fingerprint,'started':datetime.now(timezone.utc).isoformat()}
            starts.write(json.dumps(descriptor)+'\n')
            requests,calls,browsers=[],[],[]
            row={}
            started=time.monotonic()
            try:
                options=SimpleNamespace(case=item['case'],product='nautilus-core',suite_file=case['suite'],
                    grader_contract=case['grader'],expected_publication='revision',terminal_checker=checker,
                    node=args.node,desktop_trial=args.desktop_trial,artifacts=args.output/'candidates',adapter_version=item['version'])
                with patch('n06_app.default_provider',return_value=provider), offered_tools(provider.base_url,requests), evidence(calls,browsers,options.artifacts):
                    row=run(options)
                if (row['adapter_version'],row['model'],row['protocol']) != (item['version'],plan['model'],plan['protocol']):
                    raise ValueError('changed_configuration')
            except Exception as error:
                row.update(reward=0,failure='evaluation_exception',error_type=type(error).__name__,
                           attempt_wall_seconds=round(time.monotonic()-started,3),main_wall_seconds=row.get('main_wall_seconds'))
            row.update(descriptor,observed_requests=requests,dispatched_tools=calls,browser_checks=browsers,billed_usd=None)
            trials.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n')
            print(slot,item['version'],row['reward'],row['failure'],row['main_wall_seconds'],flush=True)
            if row['failure']=='evaluation_exception':
                break
            infra=row['failure'] in ('timeout','network_error','provider_network','provider_quota')
            consecutive_infra=consecutive_infra+1 if infra else 0
            if consecutive_infra>=2:
                break
            experimental_failure |= item['version']==17 and row['reward']==0
            if experimental_failure and slot%2==0:
                break


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan',type=Path,default=PLAN)
    for field in ('desktop-trial','node'):
        cli.add_argument('--'+field,type=Path,required=True)
    cli.add_argument('--output',type=Path)
    cli.add_argument('--preflight',action='store_true')
    args=cli.parse_args()
    if not args.preflight and args.output is None:
        cli.error('--output is required unless --preflight is used')
    main(args)
