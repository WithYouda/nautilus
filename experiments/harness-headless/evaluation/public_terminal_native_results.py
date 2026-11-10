"""Export only scores and numeric observations from private native Harbor jobs."""
import argparse
from collections import Counter
import json
from pathlib import Path

from public_terminal_results import native_counters, seconds

HERE = Path(__file__).resolve().parent
SUITE = json.loads((HERE / 'p01-native-suite.json').read_text())


def summarize(jobs):
    rows = []
    for entry in SUITE['order']:
        files = sorted((jobs / ('p01-' + entry)).glob('*/result.json'))
        if not files:
            rows.append({'entry': entry, 'status': 'missing', 'reward': None, 'billed_usd': None})
        for file in files:
            result = json.loads(file.read_text())
            agent = result.get('agent_result') or {}
            meta = agent.get('metadata') or {}
            error = result.get('exception_info') or {}
            reward = ((result.get('verifier_result') or {}).get('rewards') or {}).get('reward')
            report_path = file.parent / 'verifier/ctrf.json'
            report = json.loads(report_path.read_text()).get('results', {}) if report_path.exists() else {}
            tests = report.get('summary') or {}
            trajectory_path = file.parent / 'agent/trajectory.json'
            trajectory = json.loads(trajectory_path.read_text()) if trajectory_path.exists() else None
            steps = (trajectory or {}).get('steps') or []
            calls = [call for step in steps for call in step.get('tool_calls') or []]
            durations = {}
            for phase in ('environment_setup', 'agent_setup', 'agent_execution', 'verifier'):
                timing = result.get(phase) or {}
                durations[phase + '_seconds'] = seconds(timing.get('started_at'), timing.get('finished_at'))
            info = result.get('agent_info') or {}
            rows.append({
                'entry': entry, 'suite_version': SUITE['suite_version'],
                'status': 'error' if error else 'graded' if reward is not None else 'missing_grade',
                'error_type': error.get('exception_type'), 'reward': reward,
                'official_tests': tests.get('tests'), 'official_tests_passed': tests.get('passed'),
                'test_status': {t['name'].rsplit('::', 1)[-1]: t['status'] for t in report.get('tests', [])},
                'task_checksum': result.get('task_checksum'), 'recorded_client_version': info.get('version'),
                'requested_model': SUITE['products'][entry]['model'],
                'trajectory_models': sorted({s['model_name'] for s in steps if s.get('model_name')}),
                'started_at': result.get('started_at'), **durations,
                'wall_seconds': seconds(result.get('started_at'), result.get('finished_at')),
                'native_tool_calls': len(calls) if trajectory is not None else meta.get('native_tool_calls'),
                'native_tools': dict(Counter(c['function_name'] for c in calls)) if trajectory is not None else None,
                'atif_agent_steps': sum(s.get('source') == 'agent' for s in steps) if trajectory is not None else None,
                'model_requests': None,
                'usage': {k: agent.get(k) for k in ('n_input_tokens', 'n_output_tokens', 'n_cache_tokens')},
                'native_usage_events': native_counters(meta.get('usage_events')),
                'client_reported_usd': agent.get('cost_usd'), 'billed_usd': None,
            })
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('jobs', type=Path)
    print(json.dumps(summarize(parser.parse_args().jobs), ensure_ascii=False, indent=2))
