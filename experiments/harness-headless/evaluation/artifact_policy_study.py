"""Measure one change to the offered work tools through ordinary App requests."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from artifact_pairs import digest, verify
from n06_app import HERE, run

PLAN = HERE / 'artifact-policy-study.json'


@contextmanager
def offered_tools(url, requests):
    send = httpx.AsyncClient.send

    async def record(client, request, *args, **kwargs):
        if request.url.host == httpx.URL(url).host and request.url.path.endswith('/chat/completions'):
            body = json.loads(request.content)
            if body.get('stream'):
                tools = body.get('tools', [])
                requests.append({
                    'names': [tool['function']['name'] for tool in tools],
                    'wire_bytes': len(request.content),
                    'tools_bytes': len(json.dumps(tools, ensure_ascii=False, separators=(',', ':')).encode()),
                })
        return await send(client, request, *args, **kwargs)

    with patch.object(httpx.AsyncClient, 'send', record):
        yield


def main(args):
    plan = json.loads(args.plan.read_text())
    provider = verify(plan, args.desktop_trial)
    fingerprint = digest(args.plan.read_bytes())
    args.output.mkdir(parents=True, exist_ok=False)
    quality_failure = False
    consecutive_infra = 0
    with (args.output / 'trials.jsonl').open('x', buffering=1) as trials, (
            args.output / 'starts.jsonl').open('x', buffering=1) as starts:
        for slot, item in enumerate(plan['schedule'], 1):
            case = plan['cases'][item['case']]
            descriptor = dict(item, slot=slot, plan_sha256=fingerprint, started=datetime.now().astimezone().isoformat())
            starts.write(json.dumps(descriptor) + '\n')
            requests = []
            start = time.monotonic()
            try:
                options = SimpleNamespace(case=item['case'], product='nautilus-core', suite_file=case['suite'],
                                          grader_contract=case['grader'], expected_publication=case['publication'],
                                          node=args.node, desktop_trial=args.desktop_trial,
                                          artifacts=args.output / 'candidates', adapter_version=item['version'])
                with offered_tools(provider.base_url, requests):
                    row = run(options)
                if row['adapter_version'] != item['version'] or row['model'] != plan['model'] or row['protocol'] != plan['protocol']:
                    raise RuntimeError('changed_configuration')
                if item['case'] == 'N08':
                    names = [action['name'] for action in row['actions']]
                    reproduced = any(r.get('observed_push_type_error') for group in row['model_requests_with_diagnosis'] for r in group)
                    writes = [i for i, name in enumerate(names) if name in ('artifact_edit', 'artifact_propose', 'artifact_create')]
                    row['reproduced_before_change'] = bool(reproduced and writes and 'artifact_inspect' in names[:writes[0]])
                    if row['reward'] and not row['reproduced_before_change']:
                        row.update(reward=0, failure='no_prior_reproduction')
            except Exception as error:
                row = {'reward': 0, 'failure': 'evaluation_exception', 'error_type': type(error).__name__,
                       'main_wall_seconds': round(time.monotonic() - start, 3)}
            row.update(descriptor, observed_requests=requests, billed_usd=None)
            trials.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            print(slot, row['case'], row['version'], row['reward'], row['failure'], row['main_wall_seconds'], flush=True)
            if row['failure'] == 'evaluation_exception':
                break
            infra = row['failure'] in ('timeout', 'network_error', 'provider_network', 'provider_quota')
            consecutive_infra = consecutive_infra + 1 if infra else 0
            if consecutive_infra >= 2:
                break
            quality_failure |= item['version'] == 15 and row['reward'] == 0
            if quality_failure and slot >= plan.get('screening_slots', 4) and slot % 2 == 0:
                print('Stopping at the registered pair boundary after an experimental failure.', flush=True)
                break


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--plan', type=Path, default=PLAN)
    for arg in ('desktop-trial', 'node', 'output'):
        cli.add_argument('--' + arg, type=Path, required=True)
    main(cli.parse_args())
