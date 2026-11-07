"""Run the registered first holdout cohort using isolated, serial product trials."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import time

from artifact_pairs import digest, observe
import holdout_cards
import holdout_sources
from n06_app import HERE, ROOT
from trial_provider import default_provider

PLAN = HERE / 'holdout-study.json'
INFRASTRUCTURE = {
    'environment', 'evaluation_exception', 'grader_environment', 'missing_executable', 'missing_provider',
    'model_unavailable', 'network_error', 'provider_auth', 'provider_network', 'provider_quota',
    'timeout', 'unavailable_protocol',
}


def validate(plan, args):
    for name, expected in plan['files'].items():
        if digest((HERE / name).read_bytes()) != expected:
            raise ValueError(f'Frozen evaluation file changed: {name}')
    subprocess.run(['git', 'diff', '--quiet', plan['product_commit'], '--', 'backend/app', 'backend/migrations',
                    'frontend/src', 'frontend/scripts/artifact-check', 'experiments/harness-headless/bridge.mjs',
                    'experiments/harness-headless/persistence.mjs', 'experiments/harness-headless/package-lock.json'],
                   check=True, cwd=ROOT)
    for path in (args.node, args.mcp_python, args.opencode):
        if not path.is_file():
            raise FileNotFoundError(path)
    for name in ('codex', 'dsh', 'claude', 'chromium'):
        if not shutil.which(name):
            raise FileNotFoundError(name)
    provider = default_provider(args.desktop_trial)
    if (provider.model, provider.provider_kind) != (plan['app_model'], plan['app_protocol']):
        raise ValueError('The trial provider differs from the registered App comparison.')
    return provider


async def run(args):
    plan = json.loads(PLAN.read_text())
    provider = validate(plan, args)
    fingerprint = digest(PLAN.read_bytes())
    # Exclusive creation prevents a replay from replacing a measured first attempt.
    args.output.mkdir(parents=True, exist_ok=False)
    consecutive_infrastructure = 0
    with (args.output / 'starts.jsonl').open('x', buffering=1) as starts, (
            args.output / 'trials.jsonl').open('x', buffering=1) as trials:
        for slot, item in enumerate(plan['schedule'], 1):
            product, case = item['product'], item['case_id']
            descriptor = dict(item, slot=slot, plan_sha256=fingerprint, cohort_started_at=datetime.now(timezone.utc).isoformat())
            starts.write(json.dumps(descriptor) + '\n')
            start = time.monotonic()
            try:
                if case == 'H01':
                    wire = []
                    if product.startswith('nautilus-'):
                        with observe(provider.base_url, wire):
                            row = await holdout_cards.run(product, args, args.output)
                        row['requests'] = wire
                    else:
                        row = await holdout_cards.run(product, args, args.output)
                else:
                    row = await holdout_sources.run(product, args)
            except Exception as error:
                row = {'reward': 0, 'failure': 'evaluation_exception', 'error_type': type(error).__name__,
                       'main_wall_seconds': round(time.monotonic() - start, 3)}
            row.update(descriptor, attempt_wall_seconds=round(time.monotonic() - start, 3), billed_usd=None)
            trials.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
            print(slot, case, product, row['reward'], row['failure'], row['main_wall_seconds'], flush=True)
            consecutive_infrastructure = consecutive_infrastructure + 1 if row['failure'] in INFRASTRUCTURE else 0
            if consecutive_infrastructure == 2:
                print('Stopped after two consecutive infrastructure failures.', flush=True)
                break


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('desktop-trial', 'node', 'mcp-python', 'opencode', 'output'):
        cli.add_argument('--' + name, type=lambda value: Path(value).absolute(), required=True)
    asyncio.run(run(cli.parse_args()))
