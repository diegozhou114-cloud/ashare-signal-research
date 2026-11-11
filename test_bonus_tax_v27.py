"""Financial boundary and source-tamper regressions for conditional coefficients."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bonus_tax_v27 import dividend_components
from audit_bonus_rules_v27 import check_coefficients, check_span, PUB
import asr_collect_rules_v27 as collector


class BonusTaxTests(unittest.TestCase):
    def calc(self, **kwargs):
        values = dict(cash='0.1', bonus='0.2', nominal_cny='1', transfer='0',
                      transfer_tax='OTHER_OR_UNKNOWN', record_date='2015-06-12')
        return dividend_components(**(values | kwargs))

    def test_legacy_mixed_upfront_is_not_cash_times95percent(self):
        value = self.calc()
        self.assertEqual(value['cash_after_cash_bonus_upfront_per_old_share'], '0.085')
        self.assertEqual(Decimal(value['by_holding_tier']['SHORT']['cash_bonus_supplement_cny_per_old_share']), Decimal('.045'))

    def test_modern_long_tax_zero(self):
        value = self.calc(record_date='2017-05-26')
        self.assertEqual(Decimal(value['cash_bonus_upfront_tax_cny_per_old_share']), 0)
        self.assertEqual(Decimal(value['by_holding_tier']['LONG']['full_final_tax_cny_per_old_share']), 0)

    def test_nominal_missing_never_defaults_one(self):
        value = self.calc(nominal_cny=None)
        self.assertIsNone(value['bonus_income_cny_per_old_share'])
        self.assertIsNone(value['full_income_cny_per_old_share'])

    def test_unknown_bonus_not_zero(self):
        self.assertIsNone(self.calc(bonus=None)['bonus_income_cny_per_old_share'])

    def test_explicit_zero_bonus_needs_no_nominal(self):
        self.assertEqual(self.calc(bonus='0', nominal_cny=None)['bonus_income_cny_per_old_share'], '0')

    def test_cash_unknown_keeps_known_bonus(self):
        value = self.calc(cash=None)
        self.assertEqual(value['bonus_income_cny_per_old_share'], '0.2')
        self.assertIsNone(value['cash_bonus_income_cny_per_old_share'])

    def test_capital_transfer_cannot_be_added_as_bonus(self):
        value = self.calc(transfer='0.4', transfer_tax='SHARE_PREMIUM_EXEMPT')
        self.assertEqual(value['full_income_cny_per_old_share'], '0.3')

    def test_nonpremium_transfer_stays_unresolved(self):
        self.assertIsNone(self.calc(transfer='0.4')['full_income_cny_per_old_share'])

    def test_unknown_transfer_stays_unresolved_even_if_premium_tagged(self):
        self.assertIsNone(self.calc(transfer=None, transfer_tax='SHARE_PREMIUM_EXEMPT')['full_income_cny_per_old_share'])

    def test_face_value_is_supplied_not_universal_one(self):
        self.assertEqual(self.calc(nominal_cny='5')['bonus_income_cny_per_old_share'], '1.0')

    def test_coefficient_is_not_rounded_to_cents(self):
        value = self.calc(cash='0.5971178', bonus='0.3980785', record_date='2023-04-14')
        self.assertEqual(value['by_holding_tier']['SHORT']['full_final_tax_cny_per_old_share'], '0.199039260')

    def test_tax_exceeding_cash_is_not_clipped(self):
        self.assertEqual(self.calc(cash='0', bonus='1')['cash_after_cash_bonus_upfront_per_old_share'], '-0.05')

    def test_policy_cutoff_retains_frozen_rejection(self):
        with self.assertRaisesRegex(ValueError, 'CUTOFF'):
            self.calc(record_date='2015-09-08')

    def test_bad_numeric_inputs_rejected(self):
        for x in ['NaN', 'Infinity', '-1', '', True, 0.1]:
            with self.subTest(value=x), self.assertRaises(ValueError):
                self.calc(bonus=x)
        with self.assertRaises(ValueError):
            self.calc(nominal_cny='0')

    def test_other_investor_classes_rejected(self):
        for scope in ['H', 'QFII', 'RESTRICTED_A']:
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.calc(investor_scope=scope)

    def test_no_new_share_tax_age_or_certification(self):
        value = self.calc()
        self.assertIsNone(value['future_new_share_acquisition_date'])
        self.assertFalse(value['books_posted'])
        self.assertFalse(value['settlement_pass'])
        self.assertFalse(value['event_time_nominal_certified'])

    def test_actual_all_five_source_results_and_rational_recomputation(self):
        review = json.loads((PUB / 'source_review.json').read_text())
        self.assertEqual([c['index'] for c in review['cases']], [6, 7, 17, 18, 212])
        for case in review['cases']:
            check_coefficients(case)
        self.assertEqual(sum(c['inputs']['nominal_cny'] is None for c in review['cases']), 2)

    def test_independent_check_detects_tax_tamper(self):
        case = deepcopy(json.loads((PUB / 'source_review.json').read_text())['cases'][2])
        case['result']['cash_after_cash_bonus_upfront_per_old_share'] = '0.095'
        with self.assertRaises(AssertionError):
            check_coefficients(case)

    def test_independent_check_detects_approval_tamper(self):
        case = deepcopy(json.loads((PUB / 'source_review.json').read_text())['cases'][2])
        case['result']['event_time_nominal_certified'] = True
        with self.assertRaises(AssertionError):
            check_coefficients(case)

    def test_exact_raw_quote_offsets_are_verified(self):
        proof = deepcopy(json.loads((PUB / 'source_review.json').read_text())['rules']['bonus_face_income']['evidence'])
        check_span(proof)
        proof['start'] += 1
        with self.assertRaises(AssertionError):
            check_span(proof)

    def test_cached_redirect_reuses_terminal_response_without_network(self):
        with patch.object(collector.requests, 'request', side_effect=AssertionError('Network forbidden')):
            original = json.loads(collector.MANIFEST.read_text())[0]
            result = collector.fetch(original['request']['url'], params=original['request']['params'])
        self.assertEqual(result['index'], 1)
        self.assertNotIn('redirect_to', result)

    def test_registered_budget_blocks_request_before_network(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            spec = root / 'spec.json'
            spec.write_text(json.dumps({'network': {'max_requests': 0}}))
            with patch.multiple(collector, ROOT=root, SPEC=spec, DATA=root / 'http', MANIFEST=root / 'manifest.json'), patch.object(collector.requests, 'request') as network:
                with self.assertRaisesRegex(ValueError, 'budget'):
                    collector.fetch('https://example.com')
                network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
