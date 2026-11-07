"""Compare the three original-location attempts with the two frozen N08 cohorts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from analyze_artifact_pairs import resource_totals

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def read_cohort(folder, plan, version, source):
    rows = [r for r in map(json.loads, (folder/'trials.jsonl').read_text().splitlines())
            if r['case_id'] == 'N08' and r['product'] == 'nautilus-core']
    if [r['replicate'] for r in rows] != [item['pair'] for item in plan['schedule']]:
        raise ValueError('Incomplete or unmatched cohort')
    trials = []
    for row in rows:
        case = plan['cases']['N08']
        for key in ('suite_sha256','task_sha256','fixture_sha256'):
            if key in row and row[key] != case[key]:
                raise ValueError(f'Changed {key}')
        if row.get('grader_contract',case['grader']) != case['grader'] or row.get('adapter_version',version) != version:
            raise ValueError('Changed contract')
        candidate = row.get('candidate_sha256')
        changes = None
        if candidate:
            code = (folder/'candidates'/(candidate+'.json')).read_bytes()
            if sha256(code).hexdigest() != candidate:
                raise ValueError('Changed candidate')
            spec = json.loads(code)
            changes = sorted(k for k in source.keys() | spec.keys() if source.get(k) != spec.get(k))
        actions = row.get('actions',[])
        edited = any(a['name'] == 'artifact_edit' and a['status'] == 'succeeded' for a in actions)
        proposed = any(a['name'] == 'artifact_propose' for a in actions)
        def matched(point):
            return point and (point['field'],point['line'],point['column']) == ('jsFunctions',16,61) and point['excerpt'] == source['jsFunctions'].splitlines()[15]
        located = any(matched(item.get('source_location')) for item in row.get('browser_verdicts',[]) if item['target']=='original')
        delivered = any(matched(item.get('source_location')) for group in row.get('model_requests_with_diagnosis',[]) for item in group)
        trials.append({'replicate':row['replicate'],'reward':row['reward'],'original_retained':row.get('original_retained'),
                       'wall_seconds':row.get('main_wall_seconds'),'source_observed':located,'source_delivered':delivered,
                       'edit_without_proposal':edited and not proposed,'changed_fields':changes,
                       'failed_step':(row.get('grader') or {}).get('failed_step') or row.get('failure')})
    return {'resources':resource_totals(rows),'trials':trials}


def analyze(folder):
    plan_path = HERE/'original-source-location.json'
    plan = json.loads(plan_path.read_text())
    suite = json.loads((HERE/plan['cases']['N08']['suite']).read_text())
    source = json.loads((ROOT/suite['fixture']).read_text())
    cohorts = {}
    for base in plan['baselines']:
        path = ROOT/base['path']
        if sha256(path.read_bytes()).hexdigest() != base['sha256']:
            raise ValueError('Changed baseline')
        cohorts[base['adapter_version']] = read_cohort(path.parent, plan, base['adapter_version'], source)
    fingerprint = sha256(plan_path.read_bytes()).hexdigest()
    if any(json.loads(line)['plan_sha256'] != fingerprint for line in (folder/'trials.jsonl').read_text().splitlines()):
        raise ValueError('Changed treatment plan')
    version = plan['adapter_version']
    treatment = cohorts[version] = read_cohort(folder, plan, version, source)
    rows = treatment['trials']
    ready = (all(r['reward'] and r['original_retained'] and r['source_delivered'] and r['source_observed'] for r in rows)
             and sum(r['edit_without_proposal'] for r in rows) >= 2)
    return {'cohorts':cohorts,'registered_conditions_met':ready}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    print(json.dumps(analyze(parser.parse_args().folder),ensure_ascii=False,indent=2,allow_nan=False))
