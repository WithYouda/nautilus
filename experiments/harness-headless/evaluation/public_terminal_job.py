"""Run one frozen P01 entry using an isolated Harbor installation."""
import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CASE = json.loads((HERE/'p01-suite.json').read_text())
MODELS = {'nautilus':'deepseek-flash','deepseek-harness':'deepseek-flash','codex':'gpt-6.1-sol',
          'opencode-deepseek':'deepseek/deepseek-flash','claude-code-deepseek':'deepseek-flash'}


def text(*args):
    return subprocess.check_output(args,text=True).strip()


def validate(task):
    if version('harbor') != CASE['harbor_version']:
        raise ValueError('Harbor version differs from P01')
    if (text('git','-C',task,'rev-parse','HEAD') != CASE['commit'] or
            text('git','-C',task,'rev-parse','HEAD:'+task.name) != CASE['task_tree'] or
            text('git','-C',task,'status','--porcelain','--untracked-files=all','--','.')):
        raise ValueError('Task tree differs from P01')
    for filename, field in [('instruction.md','instruction_sha256'),('tests/test.sh','verifier_script_sha256'),
                            ('tests/test_outputs.py','verifier_tests_sha256')]:
        if hashlib.sha256((task/filename).read_bytes()).hexdigest() != CASE[field]:
            raise ValueError(f'Unexpected task file: {filename}')
    config = tomllib.loads((task/'task.toml').read_text())
    digests = json.loads(text('docker','image','inspect',config['environment']['docker_image'],
                              '--format','{{json .RepoDigests}}'))
    if CASE['image'] not in digests:
        raise ValueError('Pull the frozen task image before launching the trial')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('entry',choices=['oracle',*MODELS])
    parser.add_argument('--task',required=True,type=Path)
    parser.add_argument('--jobs',required=True,type=Path)
    args = parser.parse_args()
    task, jobs = args.task.resolve(), args.jobs.resolve()
    validate(task)
    job = 'p01-'+args.entry
    if (jobs/job).exists():
        raise ValueError('Use a fresh jobs directory; this trial already exists')
    agent = ('oracle' if args.entry=='oracle' else 'public_terminal_agent:NautilusTerminalAgent'
             if args.entry=='nautilus' else 'public_terminal_agent:NativeTerminalAgent')
    env = {**os.environ,'HARBOR_TELEMETRY':'0','NAUTILUS_BENCH_CLIENT':args.entry,
           'PYTHONPATH':os.pathsep.join([str(ROOT/'backend'),str(HERE)])}
    cli = [Path(sys.executable).with_name('harbor'),'run','-p',task,'-a',agent,'--jobs-dir',jobs,'--job-name',job,'-n','1']
    if args.entry != 'oracle':
        cli.extend(['-m',MODELS[args.entry]])
    subprocess.run(cli,env=env,check=True)


if __name__ == '__main__':
    main()
