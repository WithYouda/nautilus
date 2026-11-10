"""Launch one frozen native-tools P01 observation, without modifying the original suite."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from urllib.parse import urlparse

from public_terminal_job import HERE, ROOT, validate
from pilot import official_deepseek_key

SUITE = json.loads((HERE / 'p01-native-suite.json').read_text())


def codex_endpoint():
    """Keep the selected credential and its native endpoint together, without hooks/rules."""
    path = Path.home() / '.codex/config.toml'
    config = tomllib.loads(path.read_text()) if path.exists() else {}
    name = config.get('model_provider', 'openai')
    if name == 'openai':
        return config.get('openai_base_url')
    provider = config.get('model_providers', {}).get(name, {})
    endpoint = provider.get('base_url', '')
    parsed = urlparse(endpoint)
    if (provider.get('wire_api') != 'responses' or not provider.get('requires_openai_auth')
            or parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.query):
        raise ValueError('Native Codex endpoint requires a separately supported credential configuration')
    return endpoint


def configuration(entry, task, jobs, local_assets=None, codex_base_url=None):
    product = SUITE['products'][entry]
    agent = {'model_name': product['model'],
             'kwargs': {'version': product['version'], **product['kwargs']},
             'override_timeout_sec': SUITE['agent_timeout_seconds'],
             'override_setup_timeout_sec': SUITE['setup_timeout_seconds']}
    agent['import_path' if ':' in product['agent'] else 'name'] = product['agent']
    if local_assets:
        classes = {'codex': 'LocalCodex', 'opencode-deepseek': 'LocalOpenCode',
                   'claude-code-deepseek': 'LocalClaudeCode', 'deepseek-harness': 'LocalDeepSeek'}
        agent.pop('name', None)
        agent['import_path'] = 'public_terminal_native:' + classes[entry]
        agent['env'] = {'NAUTILUS_P01_NATIVE_ASSETS': str(local_assets)}
    if entry == 'deepseek-harness':
        agent['skip_model_parsing'] = True
    elif entry == 'codex' and codex_base_url:
        agent['base_url'] = codex_base_url
    elif entry == 'opencode-deepseek':
        agent.update(base_url='https://api.deepseek.com/v1', model_api_key_name='DEEPSEEK_API_KEY')
    elif entry == 'claude-code-deepseek':
        agent.update(base_url='https://api.deepseek.com/anthropic', model_api_key_name='DEEPSEEK_API_KEY')
    return {'job_name': 'p01-' + entry, 'jobs_dir': str(jobs), 'n_attempts': 1,
            'n_concurrent_trials': 1, 'retry': {'max_retries': 0},
            'agents': [agent], 'tasks': [{'path': str(task)}]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('entry', choices=SUITE['order'])
    parser.add_argument('--task', required=True, type=Path)
    parser.add_argument('--jobs', required=True, type=Path)
    parser.add_argument('--desktop-trial', required=True, type=Path)
    parser.add_argument('--local-assets', type=Path, help='Pinned local distributions; installation-only fallback, recorded separately')
    parser.add_argument('--prepare-only', action='store_true', help='Validate and save configuration without starting any client')
    args = parser.parse_args()
    task, jobs = args.task.resolve(), args.jobs.resolve()
    validate(task)
    config = configuration(args.entry, task, jobs, args.local_assets.resolve() if args.local_assets else None,
                           codex_endpoint() if args.entry == 'codex' else None)
    if (jobs / config['job_name']).exists():
        raise ValueError('This attempt exists; preserve it and use an explicitly recorded new job directory')
    from harbor.models.job.config import JobConfig
    JobConfig.model_validate(config)
    jobs.mkdir(parents=True, exist_ok=True)
    config_path = jobs / ('config-' + args.entry + '.json')
    config_path.write_text(json.dumps(config, indent=2))
    if args.prepare_only:
        print('Frozen task/image and job configuration valid:', args.entry)
        return
    # Keys stay in child environment, never in argv or the committed configuration.
    env = {k: v for k, v in os.environ.items() if not k.startswith((
        'ANTHROPIC_', 'CLAUDE_', 'OPENAI_', 'CODEX_API_', 'DEEPSEEK_', 'OPENCODE_'))}
    env.update(HARBOR_TELEMETRY='0',
               PYTHONPATH=os.pathsep.join([str(ROOT / 'backend'), str(HERE)]))
    if args.entry == 'codex':
        auth = Path.home() / '.codex/auth.json'
        if not auth.is_file():
            raise ValueError('Native Codex login is unavailable')
        env.update(CODEX_AUTH_JSON_PATH=str(auth), CODEX_FORCE_AUTH_JSON='1')
    else:
        env['DEEPSEEK_API_KEY'] = official_deepseek_key(args.desktop_trial)
    subprocess.run([str(Path(sys.executable).with_name('harbor')), 'run', '-c', str(config_path)],
                   env=env, check=True)


if __name__ == '__main__':
    main()
