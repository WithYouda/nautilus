"""Compare the registered receipt experiment with its frozen controls without model calls."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from analyze_artifact_pairs import resource_totals, task_interval

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def commit_failures(row):
    return sum(a['name'] == 'artifact_commit' and a['status'] == 'failed' for a in row.get('actions', []))


def run(trials):
    plan_path = HERE/'receipt-choice.json'
    plan = json.loads(plan_path.read_text())
    baseline = ROOT/plan['baseline']['path']
    if sha256(baseline.read_bytes()).hexdigest() != plan['baseline']['sha256']:
        raise ValueError('Baseline changed')
    control = [row for row in map(json.loads, baseline.read_text().splitlines())
               if row['product'] == plan['baseline']['product']]
    numbered = list(map(json.loads, trials.read_text().splitlines()))
    if len(control) != len(plan['schedule']) or len(numbered) != len(control):
        raise ValueError('Incomplete cohort')
    pairs = []
    for slot, (before, after, item) in enumerate(zip(control, numbered, plan['schedule']), 1):
        if (after['slot'] != slot or after['plan_sha256'] != sha256(plan_path.read_bytes()).hexdigest()
                or (after.get('executor') and after.get('adapter_version') != plan['adapter_version'])):
            raise ValueError('Treatment does not match the plan')
        for row in (before,after):
            if (row['case_id'], row['replicate'], row['product']) != (item['case'], item['pair'], item['product']):
                raise ValueError('Unmatched pair')
        for k in ('model','protocol','task_sha256','fixture_sha256','suite_sha256','grader_contract','limits'):
            if k in after and after[k] != before[k]:
                raise ValueError(f'Mismatch in {k}')
        known_times = all(r.get('main_wall_seconds') is not None for r in (before,after))
        pairs.append({'case':item['case'],'replicate':item['pair'],
                      'before_slot':before['slot'],'after_slot':after['slot'],
                      'failed_commits':[commit_failures(before),commit_failures(after)],
                      'delta_commit_failures':commit_failures(after)-commit_failures(before),
                      'delta_reward':after['reward']-before['reward'],
                      'delta_seconds':round(after['main_wall_seconds']-before['main_wall_seconds'],3) if known_times else None})
    cases = {}
    for case in plan['cases']:
        cases[case] = {}
        for label, rows in (('before',control),('numbered',numbered)):
            group = [row for row in rows if row['case_id'] == case]
            cases[case][label] = {
                **resource_totals(group),
                'attempts_with_failed_commit':sum(commit_failures(r) > 0 for r in group),
                'failed_commits':sum(commit_failures(r) for r in group),
                'originals_retained':sum(r.get('original_retained') is True for r in group),
            }
    intervals = {}
    for metric in ('delta_seconds','delta_reward','delta_commit_failures'):
        groups = [[pair[metric] for pair in pairs if pair['case'] == case] for case in cases]
        intervals[metric] = task_interval([mean(group) for group in groups]) if all(None not in group for group in groups) else None
    return {'cases':cases, 'pairs':pairs, 'descriptive_task_intervals':intervals}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials',type=Path)
    print(json.dumps(run(parser.parse_args().trials),ensure_ascii=False,indent=2,allow_nan=False))
