"""Describe all attempts. Diagnostics and alternate provider routes stay in separate cells."""
import argparse
import ast
from collections import Counter, defaultdict
import json
from math import comb, floor
from pathlib import Path
import random
import re
from statistics import mean
import unicodedata

from grade_n01 import equation


def equation_diagnostic(text):
    """Post-hoc: presence of both requested equations, allowing prose and common units."""
    if not text:
        return None
    normalized = ''.join(unicodedata.normalize('NFKC', text).split()).replace('×', '*').replace('÷', '/')
    for before, after in [('2米/秒*3秒', '2*3'), ('3秒*2米/秒', '3*2'),
                          ('6米/(3秒+3秒)', '6/(3+3)')]:
        normalized = normalized.replace(before, after)
    # Explanatory asides may appear between the arithmetic expression and its result.
    normalized = re.sub(r'\([^()=]*[\u4e00-\u9fff][^()=]*\)(?==)', '', normalized)

    def has(label, unit, answer, op):
        for match in re.finditer(label + r'[=:][0-9()+*/.-]{1,80}=\d+(?:\.0+)?' + unit
                                 + r'(?![/\w²³])', normalized, flags=re.ASCII):
            if equation(match[0], label, unit, answer, op):
                return True
        return False
    return has('总路程', '(?:米|m)', 6, ast.Mult) and has('全程平均速度', '(?:米/秒|m/s)', 1, ast.Div)


def pass_at_k(n, passed, k):
    if n < k or k < 1:
        return None
    return {'at_least_one': 1 - comb(n - passed, k) / comb(n, k), 'all': comb(passed, k) / comb(n, k)}


def quantile(values, q):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    index = (len(values) - 1) * q
    lower = floor(index)
    return values[lower] + (values[min(lower + 1, len(values) - 1)] - values[lower]) * (index - lower)


def summarize(rows):
    count = len(rows)
    passed = sum(row.get('reward') == 1 for row in rows)
    seconds = [row.get('main_wall_seconds', row.get('wall_seconds')) for row in rows]
    fees = [row.get('billed_usd') for row in rows]
    return {'attempts': count, 'passed': passed, 'pass_at_1': passed / count,
            'pass_at_3': pass_at_k(count, passed, 3),
            'failures': dict(Counter(row.get('failure') or 'unknown' for row in rows if row.get('reward') != 1)),
            'answer_equations': [equation_diagnostic(row.get('answer')) for row in rows] if rows[0]['case_id'] == 'N01' else None,
            'wall_observed': sum(t is not None for t in seconds), 'wall_p50': quantile(seconds, .5),
            'wall_p95': quantile(seconds, .95), 'billed_observed': sum(fee is not None for fee in fees),
            'usd_per_success': sum(fees) / passed if passed and None not in fees else None}


def paired_difference(pairs):
    """Each task has equal weight. Bootstrap only with multiple tasks and replication."""
    if not pairs:
        return None
    differences = []
    replicated = True
    for values in pairs.values():
        differences.append(mean(a - b for a, b in values))
        replicated &= len(values) >= 3
    bounds = None
    if len(differences) >= 2 and replicated:
        rng = random.Random(124)
        samples = [mean(rng.choices(differences, k=len(differences))) for _ in range(5000)]
        bounds = [quantile(samples, .025), quantile(samples, .975)]
    return {'tasks': len(pairs), 'pairs': sum(map(len, pairs.values())),
            'mean_difference': mean(differences), 'task_cluster_ci95': bounds}


def analyze(rows):
    cells = defaultdict(list)
    pairs = defaultdict(dict)
    first_pair_rows = []
    for row in rows:
        cells[row['cohort'], row['case_id'], row['product'], row['suite_version']].append(row)
        if row['cohort'] == 'first' and row['product'] in ('nautilus-legacy', 'nautilus-core'):
            key = (row['case_id'], row['suite_version'], row['task_sha256'], row['fixture_sha256'],
                   row.get('grader_sha256') or row.get('grader_contract'),
                   row.get('resolved_model') or row.get('model'),
                   row.get('protocol') or row.get('additional', {}).get('protocol'), row.get('replicate', 1))
            if row['product'] in pairs[key]:
                raise ValueError('duplicate matched trial')
            pairs[key][row['product']] = row
    grouped = defaultdict(list)
    for (case, *_, replicate), pair in pairs.items():
        if len(pair) != 2:
            continue
        core, old = pair['nautilus-core'], pair['nautilus-legacy']
        success = (core.get('reward') == 1, old.get('reward') == 1)
        grouped[case].append(success)
        seconds = [row.get('main_wall_seconds', row.get('wall_seconds')) for row in (core, old)]
        fees = [row.get('billed_usd') for row in (core, old)]
        first_pair_rows.append({'case': case, 'replicate': replicate, 'delta_reward': success[0] - success[1],
                                'delta_wall_seconds': round(seconds[0] - seconds[1], 3) if None not in seconds else None,
                                'delta_billed_usd': fees[0] - fees[1] if None not in fees else None})
    return {'cells': [{'cohort': cohort, 'case': case, 'product': product, 'suite_version': suite, **summarize(items)}
                      for (cohort, case, product, suite), items in sorted(cells.items())],
            'paired_app_first_attempts': first_pair_rows, 'paired_app_first_attempt_reward': paired_difference(grouped)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', type=Path)
    rows = [json.loads(line) for line in parser.parse_args().trials.read_text().splitlines()]
    print(json.dumps(analyze(rows), ensure_ascii=False, indent=2, allow_nan=False))
