"""Analyze the registered two-task study offline, without rerunning any attempt."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from statistics import mean

from analyze import analyze


def task_interval(deltas):
    # Two equally weighted task clusters give four equally likely ordered draws.
    draws = [mean(pair) for pair in product(deltas, repeat=2)]
    return {'mean_delta': mean(deltas), 'task_resample_means': draws,
            'percentile_95': [min(draws), max(draws)]}


def resource_totals(rows):
    """An unobserved usage field stays unknown, including for failed attempts."""
    def total(key):
        values = [(row.get('usage') or {}).get(key) for row in rows]
        return sum(values) if None not in values else None

    seconds = [row.get('main_wall_seconds') for row in rows]
    passed = sum(row['reward'] for row in rows)
    requests = [request for row in rows for request in row['wire']]
    actions = [action for row in rows for action in row.get('actions', [])]
    return {
        'attempts': len(rows), 'passed': passed,
        'mean_seconds': mean(seconds) if None not in seconds else None,
        'seconds_per_success': sum(seconds)/passed if passed and None not in seconds else None,
        'usage': {k: total(k) for k in ('requests','generation_ms','input_tokens','cached_tokens','output_tokens')},
        'captured_requests': len(requests),
        'total_wire_bytes': sum(item['wire_bytes'] for item in requests),
        'wire_bytes_by_field': {name: sum(item['role_bytes'][name] for item in requests)
                                for name in ('system','user','assistant','tool')},
        # The observer serializes missing or empty tools as the two-byte string "[]".
        'tool_definition_bytes': sum(item['tools_bytes'] for item in requests if item['tools_bytes'] > 2),
        'action_ms': {name: sum(a['duration_ms'] for a in actions if a['name'] == name)
                      for name in sorted({a['name'] for a in actions})},
        'failed_actions': dict(Counter(a['name'] for a in actions if a['status'] == 'failed')),
        'billed_usd': None,
    }


def summarize(plan_path, trial_path):
    plan = json.loads(plan_path.read_text())
    fingerprint = sha256(plan_path.read_bytes()).hexdigest()
    rows = [json.loads(line) for line in trial_path.read_text().splitlines()]
    if len(rows) != len(plan['schedule']):
        raise ValueError('Incomplete cohort; report available attempts separately')
    for slot, (item, row) in enumerate(zip(plan['schedule'], rows), 1):
        expected = (slot, item['case'], item['pair'], item['product'], fingerprint)
        actual = tuple(row[k] for k in ('slot','case_id','replicate','product','plan_sha256'))
        if actual != expected:
            raise ValueError(f'Trial {slot} does not match the registration')

    standard = analyze([dict(row, cohort='first') for row in rows])
    pairs = standard['paired_app_first_attempts']
    cases = {}
    for case in plan['cases']:
        cases[case] = {
            route: resource_totals([r for r in rows if r['case_id'] == case and r['product'] == route])
            for route in ('nautilus-core','nautilus-legacy')
        }
    intervals = {}
    for metric in ('delta_reward','delta_wall_seconds'):
        groups = [[p[metric] for p in pairs if p['case'] == case] for case in cases]
        intervals[metric] = (task_interval([mean(group) for group in groups])
                             if all(len(group) == 3 and None not in group for group in groups) else None)
    return {'plan_sha256': fingerprint, 'cases': cases, 'pairs': pairs, 'paired_intervals': intervals}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path)
    args = parser.parse_args()
    result = summarize(Path(__file__).with_name('artifact-pairs.json'), args.trials)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
