"""Summarize frozen holdout trials offline, including failures and unstarted slots."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from analyze import quantile
from analyze_artifact_pairs import task_interval

PLAN = Path(__file__).with_name('holdout-study.json')
APP = ('nautilus-legacy', 'nautilus-core')


def read_log(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def classify_actions(row):
    if 'actions' in row:
        return [(a['name'], a['status'] == 'failed') for a in row['actions']]
    if 'tools' in row:
        return [(a['name'], not a['ok']) for a in row['tools']]
    return None


def cell(rows):
    if not rows:
        return {'attempts': 0}
    seconds = [row.get('main_wall_seconds') for row in rows]
    passed = sum(row.get('reward') == 1 for row in rows)
    actions = [classify_actions(row) for row in rows]
    tools = None if None in actions else [action for attempt in actions for action in attempt]
    captured = [len(row['requests']) if 'requests' in row else None for row in rows]
    checks = [sum(name in ('artifact_verify', 'artifact_inspect') for name, _ in a) for a in actions if a is not None]
    native_verdicts = (rows[0]['case_id'] == 'H01' and rows[0]['product'] not in APP
                       and all(isinstance(r.get('checks'), list) for r in rows))
    return {
        'attempts': len(rows), 'passed': passed, 'pass_at_1': passed / len(rows),
        'mean_wait_seconds': mean(seconds) if None not in seconds else None,
        'sample_p50_seconds': quantile(seconds, .5), 'sample_p95_seconds': quantile(seconds, .95),
        'seconds_per_accepted': sum(seconds) / passed if passed and None not in seconds else None,
        'failures': dict(Counter(row.get('failure') or 'unknown' for row in rows if row.get('reward') != 1)),
        'observed_actions': None if tools is None else dict(Counter(name for name, _ in tools)),
        'failed_actions': None if tools is None else dict(Counter(name for name, failed in tools if failed)),
        'native_browser_verdicts': (dict(Counter('passed' if v['passed'] else 'failed' for r in rows for v in r['checks']))
                                    if native_verdicts else None),
        'observed_model_requests': sum(captured) if None not in captured else None,
        'extra_artifact_checks_after_first': (sum(max(0, count - 1) for count in checks)
                                               if rows[0]['case_id'] == 'H01' and tools is not None else None),
        'billed_usd': None,
    }


def analyze(plan, fingerprint, starts, completed):
    expected = {slot: item for slot, item in enumerate(plan['schedule'], 1)}
    for entries in (starts, completed):
        slots = [row['slot'] for row in entries]
        if len(set(slots)) != len(slots):
            raise ValueError('duplicate attempt')
        for row in entries:
            if row['plan_sha256'] != fingerprint or any(row[key] != value for key, value in expected[row['slot']].items()):
                raise ValueError('attempt differs from registration')
    begin = {row['slot']: row for row in starts}
    if any(row['slot'] not in begin for row in completed):
        raise ValueError('result without a start')
    finished = {row['slot'] for row in completed}
    interrupted = sorted(begin.keys() - finished)
    rows = completed + [dict(begin[slot], reward=0, failure='interrupted_without_result') for slot in interrupted]
    cases = {}
    pair_rows = []
    for case in sorted({item['case_id'] for item in expected.values()}):
        products = sorted({item['product'] for item in expected.values() if item['case_id'] == case})
        case_rows = [row for row in rows if row['case_id'] == case]
        cases[case] = {product: cell([r for r in case_rows if r['product'] == product]) for product in products}
        for rep in sorted({r['replicate'] for r in case_rows}):
            pair = {r['product']: r for r in case_rows if r['product'] in APP and r['replicate'] == rep}
            if set(pair) != set(APP):
                continue
            old, new = (pair[key] for key in APP)
            for key in ('suite_sha256', 'task_sha256', 'fixture_sha256', 'grader_contract', 'model'):
                if key in old and key in new and old[key] != new[key]:
                    raise ValueError(f'Unmatched {case} replicate {rep}: {key}')
            waits = (old.get('main_wall_seconds'), new.get('main_wall_seconds'))
            pair_rows.append({'case_id': case, 'replicate': rep, 'delta_reward': new['reward'] - old['reward'],
                              'delta_wait_seconds': None if None in waits else waits[1] - waits[0]})
    intervals = {}
    for key in ('delta_reward', 'delta_wait_seconds'):
        groups = [[p[key] for p in pair_rows if p['case_id'] == case] for case in cases]
        intervals[key] = (task_interval([mean(g) for g in groups])
                          if len(groups) == 2 and all(len(g) == 3 and None not in g for g in groups) else None)
    return {'plan_sha256': fingerprint, 'planned': len(expected), 'started': len(starts), 'completed': len(completed),
            'interrupted_slots': interrupted, 'unstarted_slots': sorted(expected.keys() - begin.keys()), 'cases': cases,
            'complete_pairs': pair_rows, 'task_cluster_intervals': intervals, 'billed_usd': None}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path)
    directory = cli.parse_args().directory
    result = analyze(json.loads(PLAN.read_text()), sha256(PLAN.read_bytes()).hexdigest(),
                     read_log(directory / 'starts.jsonl'), read_log(directory / 'trials.jsonl'))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
