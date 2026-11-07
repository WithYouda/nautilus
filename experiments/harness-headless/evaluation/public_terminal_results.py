"""Summarize approved public Harbor outputs; never export prompts, credentials or shell bodies."""
import argparse
from datetime import datetime
import json
from pathlib import Path

JOBS = ['oracle','nautilus','deepseek-harness','codex','opencode-deepseek','claude-code-deepseek']
TOKEN_FIELDS = {'inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens','totalTokens','input','output',
                'reasoning','total','input_tokens','output_tokens','cached_input_tokens','cache_write_input_tokens',
                'reasoning_output_tokens','cache_creation_input_tokens','cache_read_input_tokens'}


def seconds(start, end):
    return round((datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds(),3) if start and end else None


def native_counters(events):
    if events is None:
        return None
    numbers = []
    for event in events:
        if not isinstance(event,dict):
            numbers.append(None)
            continue
        observed = {k:v for k,v in event.items() if k in TOKEN_FIELDS and type(v) is int}
        cache = event.get('cache')
        if isinstance(cache,dict):
            observed['cache'] = {k:v for k,v in cache.items() if k in ('read','write') and type(v) is int}
        numbers.append(observed)
    return numbers


def summarize(jobs):
    rows = []
    for name in JOBS:
        path = jobs / ('p01-'+name)
        files = list(path.glob('*/result.json'))
        if not files:
            rows.append({'entry':name,'status':'missing'})
            continue
        for file in sorted(files):
            r = json.loads(file.read_text())
            agent = r.get('agent_result') or {}
            meta = agent.get('metadata') or {}
            failure = r.get('exception_info') or {}
            grader = r.get('verifier_result') or {}
            reward = (grader.get('rewards') or {}).get('reward')
            phase = r.get('agent_execution') or {}
            ctrf = file.parent/'verifier/ctrf.json'
            report = json.loads(ctrf.read_text())['results'] if ctrf.exists() else {}
            counts = report.get('summary',{})
            rows.append({'entry':name,'kind':'environment_qualification' if name=='oracle' else 'product',
                'status':'error' if failure else 'graded' if reward is not None else 'missing_grade',
                'error_type':failure.get('exception_type'),'reward':reward,'official_tests':counts.get('tests'),
                'official_tests_passed':counts.get('passed'),'task_checksum':r.get('task_checksum'),
                'test_status':{t['name'].rsplit('::',1)[-1]:t['status'] for t in report.get('tests',[])},
                'requested_model':meta.get('requested_model') or meta.get('model'),
                'reported_model':meta.get('reported_model'),'started_at':r['started_at'],
                'agent_seconds':seconds(phase.get('started_at'),phase.get('finished_at')),
                'wall_seconds':seconds(r['started_at'],r['finished_at']),
                'model_steps':meta.get('steps'), 'terminal_calls':meta.get('tool_executions'),
                'usage':{k:agent.get(k) for k in ('n_input_tokens','n_output_tokens','n_cache_tokens')},
                'native_tool_calls':meta.get('native_tool_calls'),'native_usage_events':native_counters(meta.get('usage_events')),
                'client_reported_usd':meta.get('reported_usd'),'billed_usd':None})
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jobs',type=Path)
    print(json.dumps(summarize(parser.parse_args().jobs),indent=2,ensure_ascii=False))
