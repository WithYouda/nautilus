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
    return {'plan_sha256': fingerprint, 'planned': len(schedule), 'started': len(starts), 'completed': len(completed),
            'incomplete_slots': sorted(incomplete), 'not_started': [i for i in range(1, len(schedule)+1) if i not in slots['starts']],
            **metrics(plan['cases'], rows, len(completed) == len(schedule))}


def metrics(case_names, rows, complete):
    cases, pairs = {}, []
    for name in case_names:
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
    adopt = complete and all(c['15']['passed'] == 3 for c in cases.values())
    if adopt:
        failed = {v:sum(sum(c[v]['failed_actions'].values()) for c in cases.values()) for v in ('12', '15')}
        adopt = failed['15'] < failed['12'] and intervals['delta_seconds']['mean_delta'] < 0
    return {'cases': cases, 'matched_pairs': pairs, 'task_intervals': intervals, 'meets_desktop_adoption_gate': adopt}


def read_log(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def combined(directory):
    phases = [('initial', PLAN), ('followup', PLAN.with_name('artifact-policy-followup.json')),
              ('final', PLAN.with_name('artifact-policy-final.json'))]
    final_plan = json.loads(phases[-1][1].read_text())
    inputs = [(PLAN, 'first_plan_sha256'), (directory/'initial/trials.jsonl', 'first_trials_sha256'),
              (directory/'curve-replay.jsonl', 'offline_replay_sha256'), (phases[1][1], 'followup_plan_sha256'),
              (directory/'followup/trials.jsonl', 'followup_trials_sha256'), (directory/'arrow-replay.jsonl', 'arrow_replay_sha256'),
              (directory/'label-controls.json', 'controls_sha256')]
    for path, key in inputs:
        if sha256(path.read_bytes()).hexdigest() != final_plan[key]:
            raise ValueError(f'Frozen input differs: {path.name}')
    rows, reviewed = [], []
    cohorts = {}
    for name, plan_path in phases:
        starts = read_log(directory/name/'starts.jsonl')
        trials = read_log(directory/name/'trials.jsonl')
        cohorts[name] = analyze(json.loads(plan_path.read_text()), sha256(plan_path.read_bytes()).hexdigest(), starts, trials)
        rows.extend(dict(row, source=name) for row in trials)
        for slot in cohorts[name]['incomplete_slots']:
            rows.append(dict(starts[slot-1], source=name, reward=0, failure='interrupted'))
    for phase, file, contract in [('initial', 'curve-replay.jsonl', 'N08/behavior-v3'),
                                  ('followup', 'arrow-replay.jsonl', 'N08/behavior-v4')]:
        replay = {v['candidate_digest']:v for v in read_log(directory/file)}
        affected = [r for r in rows if r['case'] == 'N08' and r['source'] == phase and r['reward'] == 0]
        if {r['candidate_sha256'] for r in affected} != set(replay):
            raise ValueError('Missing or unmatched replay')
        for row in affected:
            result = replay[row['candidate_sha256']]
            if not (row['failure'] == 'verification' and row['grader']['failed_step'] == 'render'
                    and result['contract'] == contract and result['passed'] and result['parent_digest'] == row['fixture_sha256']
                    and row['publication_matches'] and row['original_retained'] and row['status'] == 'succeeded'
                    and row['reproduced_before_change'] and row['main_wall_seconds'] <= row['limits']['main_wall_limit_seconds']):
                raise ValueError('Replay does not isolate the identified grading failure')
            reviewed.append({'source':phase, 'slot':row['slot'], 'original_grade':0, 'offline_grade':1,
                             'contract':contract, 'candidate_sha256':row['candidate_sha256']})
            row.update(reward=1, failure=None)
    completed_cells = {(r['case'], r['replicate'], r['version']) for r in rows}
    planned_cells = {(r['case'], r['replicate'], r['version']) for r in json.loads(PLAN.read_text())['schedule']}
    if len(completed_cells) != len(rows) or not completed_cells <= planned_cells:
        raise ValueError('Repeated or off-plan observation')
    completed = sum(c['completed'] for c in cohorts.values())
    return {'cohorts_as_registered': cohorts, 'post_hoc_scores': reviewed, 'combined_with_disclosed_curve_replays': {
        'planned_unique_slots': len(planned_cells), 'completed': completed,
        **metrics(final_plan['cases'], rows, completed == len(planned_cells))}}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path)
    cli.add_argument('--combined', action='store_true', help='Read all three cohorts and the frozen replay records')
    args = cli.parse_args()
    result = (combined(args.directory) if args.combined else
              analyze(json.loads(PLAN.read_text()), sha256(PLAN.read_bytes()).hexdigest(),
                      read_log(args.directory/'starts.jsonl'), read_log(args.directory/'trials.jsonl')))
    print(json.dumps(result, ensure_ascii=False, indent=2))
