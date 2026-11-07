"""Summarize only started first attempts from the frozen state-policy screen."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from analyze_artifact_pairs import task_interval

PLAN = Path(__file__).with_name('artifact-policy-study.json')


def summary(rows):
    if not rows:
        return {'attempts': 0}
    passed = sum(row['reward'] for row in rows)
    seconds = [row.get('main_wall_seconds') for row in rows]
    actions = None if any('actions' not in row for row in rows) else [
        a for row in rows for a in row['actions'] if a['status'] == 'failed']
    return {'attempts': len(rows), 'passed': passed, 'mean_seconds': mean(seconds) if None not in seconds else None,
            'seconds_per_accepted': sum(seconds) / passed if passed and None not in seconds else None,
            'failed_actions': dict(Counter(a['name'] for a in actions)) if actions is not None else None,
            'model_requests': sum(len(r['observed_requests']) for r in rows) if all('observed_requests' in r for r in rows) else None,
            'billed_usd': None}


def analyze(plan, fingerprint, starts, completed):
    schedule = plan['schedule']
    slots = {}
    for kind, rows in [('starts', starts), ('completed', completed)]:
        ids = [r['slot'] for r in rows]
        if ids != list(range(1, len(rows) + 1)):
            raise ValueError(f'Unexpected {kind} order')
        for row in rows:
            if row['plan_sha256'] != fingerprint or any(row[k] != v for k,v in schedule[row['slot']-1].items()):
                raise ValueError('Study registration mismatch')
        slots[kind] = set(ids)
    if not slots['completed'] <= slots['starts']:
        raise ValueError('Observation without a start')
    incomplete = slots['starts'] - slots['completed']
    rows = completed + [dict(starts[slot-1], reward=0, failure='interrupted') for slot in sorted(incomplete)]
    cases, pairs = {}, []
    for name in plan['cases']:
        case = [r for r in rows if r['case'] == name]
        cases[name] = {str(v): summary([r for r in case if r['version'] == v]) for v in (12, 15)}
        for pair in sorted({r['replicate'] for r in case}):
            matched = {r['version']:r for r in case if r['replicate'] == pair}
            if set(matched) != {12,15}:
                continue
            old, new = matched[12], matched[15]
            for key in ('task_sha256','fixture_sha256','grader_contract','suite_sha256','model','protocol'):
                if key in old and key in new and old[key] != new[key]:
                    raise ValueError(f'Unmatched field {key}')
            waits = [r.get('main_wall_seconds') for r in (old, new)]
            pairs.append({'case': name, 'replicate': pair, 'delta_reward': new['reward'] - old['reward'],
                          'delta_seconds': round(waits[1] - waits[0], 3) if None not in waits else None})

    intervals = {}
    for key in ('delta_reward', 'delta_seconds'):
        groups = [[p[key] for p in pairs if p['case'] == name] for name in cases]
        intervals[key] = (task_interval([mean(group) for group in groups]) if len(groups) == 2
                          and all(len(group) == 3 and None not in group for group in groups) else None)
    adopt = len(completed) == len(schedule) and all(c['15']['passed'] == 3 for c in cases.values())
    if adopt:
        failed = {v:sum(sum(c[v]['failed_actions'].values()) for c in cases.values()) for v in ('12', '15')}
        adopt = failed['15'] < failed['12'] and intervals['delta_seconds']['mean_delta'] < 0
    return {'plan_sha256': fingerprint, 'planned': len(schedule), 'started': len(starts), 'completed': len(completed),
            'incomplete_slots': sorted(incomplete), 'not_started': [i for i in range(1, len(schedule)+1) if i not in slots['starts']],
            'cases': cases, 'matched_pairs': pairs, 'task_intervals': intervals, 'meets_desktop_adoption_gate': adopt}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path)
    directory = cli.parse_args().directory
    def rows(name):
        return [json.loads(line) for line in (directory / name).read_text().splitlines()]
    result = analyze(json.loads(PLAN.read_text()), sha256(PLAN.read_bytes()).hexdigest(), rows('starts.jsonl'), rows('trials.jsonl'))
    print(json.dumps(result, ensure_ascii=False, indent=2))
