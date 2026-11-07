"""Hand-countable examples for the evaluation protocol; no provider or browser."""
import unittest
from analyze import analyze, equation_diagnostic, paired_difference, pass_at_k, summarize


class AnalysisTest(unittest.TestCase):
    def test_missing_reward_and_fee(self):
        rows = [{'case_id': 'N01', 'reward': 1, 'wall_seconds': 2, 'billed_usd': 2},
                {'case_id': 'N01', 'wall_seconds': 4}]
        cell = summarize(rows)
        self.assertEqual((cell['pass_at_1'], cell['wall_p50'], cell['failures']), (.5, 3, {'unknown': 1}))
        self.assertIsNone(cell['usd_per_success'])
        self.assertIsNone(summarize([rows[1]])['usd_per_success'])
        rows[1]['billed_usd'] = 4
        self.assertEqual(summarize(rows)['usd_per_success'], 6)

    def test_success_and_stability(self):
        self.assertEqual(pass_at_k(4, 2, 2), {'at_least_one': 1-1/6, 'all': 1/6})
        self.assertIsNone(pass_at_k(1, 1, 3))

    def test_pair_only_matching_cases_and_providers(self):
        base = dict(cohort='first', suite_version='v1', case_id='N01', task_sha256='t', fixture_sha256='f',
                    resolved_model='M', protocol='P', product='nautilus-core', reward=1, wall_seconds=8)
        old = base | dict(product='nautilus-legacy', reward=0, wall_seconds=2)
        result = analyze([base, old, old | dict(resolved_model='different'), old | dict(cohort='diagnostic')])
        self.assertEqual(result['paired_app_first_attempts'][0]['delta_wall_seconds'], 6)
        self.assertEqual(result['paired_app_first_attempt_reward'],
                         dict(tasks=1, pairs=1, mean_difference=1, task_cluster_ci95=None))
        self.assertEqual(paired_difference({'a': [(1, 0)] * 3, 'b': [(1, 0)] * 3})['task_cluster_ci95'], [1, 1])

    def test_math_diagnostic(self):
        self.assertIsNone(equation_diagnostic(None))
        self.assertTrue(equation_diagnostic('总路程 = 2 米/秒 × 3 秒 = 6 米\n全程平均速度 = 6 米 ÷ (3 秒 + 3 秒) = 1 米/秒'))
        self.assertFalse(equation_diagnostic('总路程=2×3=6米，全程平均速度=6÷3=1米/秒'))


if __name__ == '__main__':
    unittest.main()
