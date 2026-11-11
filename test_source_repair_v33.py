"""Challenge the repairs with wrong roles, imputed values and false certifications."""
from copy import deepcopy
import json
import socket
import unittest
from unittest.mock import patch

from asr_source_repair_v33 import ROOT, PUB, prepare_overlay, verify_event


class SourceRepairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.review = json.loads((PUB/'source_review.json').read_text())
        cls.pack = {e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events = {e['index']:e for e in cls.review['events']}
        cls.priors = {i:next(e for e in json.loads((ROOT/r['prior_source_review']).read_text())['events'] if e['index']==i)
                      for i,r in cls.events.items()}

    def reject(self, index, mutation):
        e = deepcopy(self.events[index]); mutation(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.pack[index],self.priors[index])

    def test_fixed_scope_works_offline_and_keeps_entire_population(self):
        with patch.object(socket,'socket',side_effect=AssertionError('No data network allowed')):
            progress, (events,linked,queue,summary), _ = prepare_overlay()
        self.assertEqual([r['index'] for r in progress],list(range(216)))
        self.assertEqual([r['index'] for r in queue],list(range(216)))
        self.assertEqual(len(linked),2038)
        self.assertEqual(sum(e['associations'] for e in events),770)
        self.assertEqual(summary['source_associations_by_model'],dict(asr=630,ridge=128,tsp_reversal_adapted=12))
        self.assertEqual(summary['repair_associations'],41)
        self.assertIsNone(summary['qualified_win_rate'])
        self.assertFalse(summary['new_pnl_computed'])

    def test_missing_cash_cannot_be_imputed_as_zero(self):
        for i in [21,124,134,202]:
            with self.subTest(index=i):
                self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value='0'))

    def test_cash_conflict_cannot_be_resolved_by_majority(self):
        self.reject(134,lambda e:e.update(unresolved_gross_amount_conflict=False))
        self.reject(134,lambda e:e['source_conflicts'][0].update(resolved=True))
        self.reject(134,lambda e:e['documents'].pop())

    def test_unreadable_associated_source_cannot_be_declared_read(self):
        self.reject(80,lambda e:e.update(all_associated_documents_reviewed=True))

    def test_prior_plan_and_annual_totals_cannot_replace_current_cash(self):
        for i,value in [(69,'0.125'),(113,'0.608'),(114,'0.4'),(188,'0.209'),(207,'0.5'),(212,'0.6')]:
            with self.subTest(index=i):self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value=value))

    def test_other_share_class_date_is_not_a_payment_date(self):
        self.reject(114,lambda e:e['fields']['cash_pay_date_announced'].update(value='2021-06-03'))

    def test_share_credit_date_cannot_become_unannounced_listing(self):
        self.reject(212,lambda e:e['fields'].update(first_trading_date_announced=deepcopy(e['fields']['share_credit_date_announced'])))

    def test_mixed_shares_and_rounded_amounts_do_not_certify_final_rates(self):
        for i in [114,134,188,207,212]:
            with self.subTest(index=i):
                self.reject(i,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_mixed_bonus_does_not_erase_direct_no_withholding_clause(self):
        self.reject(212,lambda e:e['tax_terms'].update(initial_withholding_rate=None))

    def test_personal_initial_net_cannot_be_synthesized_from_gross(self):
        self.reject(113,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.362'))

    def test_supplement_units_and_source_precision_are_preserved(self):
        self.reject(114,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
        self.reject(188,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.4180162'))

    def test_derived_rates_cannot_be_labelled_source_quoted_rates(self):
        self.reject(113,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_tax_scope_and_raw_quote_tampering_are_rejected(self):
        self.reject(69,lambda e:e['tax_terms'].update(investor_scope='QFII'))
        self.reject(113,lambda e:e['fields']['cash_pay_date_announced']['evidence'][0].update(start=0))

    def test_conditional_fractional_allocation_rule_cannot_be_shortened(self):
        self.reject(207,lambda e:e.update(allocation_rounding_evidence=[]))

    def test_supplementary_year_conflict_cannot_be_silently_corrected(self):
        self.reject(202,lambda e:e['source_conflicts'][-1].update(resolved=True))

    def test_issuer_clauses_do_not_certify_actual_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(flag=k):self.reject(69,lambda e:e.update({k:True}))


if __name__ == '__main__':
    unittest.main()
