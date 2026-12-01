import unittest

from asr_inherited_pauses_v96 import pause_on
from research.reaudit_continuous_halts import equivalent_prior_halts


class HaltReauditTests(unittest.TestCase):
    def test_same_interval_with_exact_open_supersedes_redundant_date_only_notice(self):
        date_only = dict(fact_id='test', symbol='sh600637', start_date='2014-05-29',
                         start_precision='DATE_ONLY', end_date='2014-11-24',
                         end_kind='RESUMPTION_EXCLUSIVE')
        exact = dict(date_only, start_precision='OPEN')
        for original in ([date_only, exact], [exact, date_only], [exact, exact]):
            normalized = equivalent_prior_halts(original)
            self.assertEqual(normalized, [exact])
            for day in ['2014-05-28', '2014-05-29', '2014-05-30', '2014-11-24']:
                self.assertEqual(bool(pause_on(original, 'sh600637', day)),
                                 bool(pause_on(normalized, 'sh600637', day)))
        with self.assertRaisesRegex(ValueError, 'Conflicting dates'):
            equivalent_prior_halts([exact, dict(date_only, end_date='2014-11-23')])
