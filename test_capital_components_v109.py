"""Protect the distinction between missing terms and a closed integer identity."""
from copy import deepcopy
import unittest

from research.derive_capital_components_v109 import derive, STATUS


class CapitalComponentTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(symbol='sh600073', record_date='2013-06-04', ex_date='2013-06-05',
            announcement_id='62535623', component='bonus_per_share', known_component='transfer_per_share',
            scope='SAME_EVENT_SAME_SHARE_BASE_CLOSED_CHANGE_TABLE',
            other_changes_excluded_by_reviewed_table=True, before_shares=747941037,
            after_shares=822735141, known_added_shares=74794104,
            source_file='original.pdf', source_sha256='frozen', source_bindings=[])

    def test_published_integer_delta_preserves_rounding(self):
        fact = derive(self.case)
        self.assertEqual(fact['status'], STATUS)
        self.assertEqual(fact['value'], '0')
        self.assertFalse(fact['literal_zero'])
        self.assertFalse(fact['account_settlement_ready'])

    def test_open_composition_or_other_base_cannot_prove_zero(self):
        for key, value in [('scope', 'TOTALS_ONLY'), ('other_changes_excluded_by_reviewed_table', False),
                           ('known_component', 'bonus_per_share')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                derive(dict(self.case, **{key: value}))

    def test_float_ratio_rounding_or_nonzero_residual_is_rejected(self):
        for value in [74794103.7, 74794103, -1, True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                derive(dict(self.case, known_added_shares=value))

    def test_capital_equation_does_not_prove_zero_cash_or_credit(self):
        for component in ['cash_per_share', 'share_credit_date_announced']:
            with self.subTest(component=component), self.assertRaises(ValueError):
                derive(dict(self.case, component=component))

    def test_source_candidates_are_not_mutated_or_promoted_to_settlement(self):
        original = deepcopy(self.case)
        fact = derive(self.case)
        self.assertEqual(self.case, original)
        for key in ['cash_inferred', 'complete_scheme_certified', 'individual_allocation_certified',
                    'share_credit_certified', 'tax_settlement_certified']:
            self.assertIs(fact[key], False)


if __name__ == '__main__':
    unittest.main()
