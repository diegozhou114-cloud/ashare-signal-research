"""Financial boundary cases from the seventh fixed source batch."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch07 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch07'


class Batch07Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError,StopIteration)):
            verify_event(e,self.originals[i])

    def test_fixed_twenty_events(self):
        self.assertEqual(list(self.events),list(range(154,174)))
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertEqual(verify_event(e,self.originals[i]),i in [154,155,156,162,166,167,172])

    def test_cash_per10_not_per_share(self):
        self.reject(156,lambda e:e['fields']['gross_cash_per_share'].update(value='3.60',unit_shares=1))

    def test_final_cash_precision_not_proposal(self):
        self.reject(154,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='2'))

    def test_final_transfer_precision_not_proposal(self):
        self.reject(157,lambda e:e['fields']['transfer_per_share'].update(literal_amount='7'))

    def test_shared_unit_cash_not_bonus_amount(self):
        self.reject(160,lambda e:e['fields']['gross_cash_per_share'].update(value='0.6',literal_amount='6.00'))

    def test_known_cash_not_unknown(self):
        self.reject(158,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_known_zero_not_unknown(self):
        self.reject(172,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_unknown_bonus_not_zero(self):
        self.reject(168,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_unchanged_capital_not_explicit_zero(self):
        self.reject(169,lambda e:e['fields']['transfer_per_share'].update(value='0'))

    def test_cross_page_zero_cannot_omit_suffix(self):
        self.reject(166,lambda e:e['fields']['transfer_per_share']['evidence'].pop())

    def test_personal_initial_not_synthesized(self):
        for i in [154,155,156,157,158,159,162,163,166,167,168,172,173]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=e['fields']['gross_cash_per_share']['value']))

    def test_initial_literal_precision(self):
        self.reject(170,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.4750'))

    def test_qfii_not_personal_initial(self):
        self.reject(161,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.09'))

    def test_supplement_not_direct_final_rate(self):
        self.reject(156,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_supplement_units_not_per_share(self):
        self.reject(172,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_supplement_literal_precision(self):
        self.reject(164,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.2'))

    def test_old_long_no_supplement_keeps_initial_tax(self):
        for i in [165,170,171]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_initial_five_percent_not_zero(self):
        self.reject(170,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_uncertified_holder_deadline_not_custody_cash(self):
        self.reject(155,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-09-18'))

    def test_year_end_payment_not_custody_cash(self):
        self.reject(155,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-12-31'))

    def test_alias_payment_needs_depository_definition(self):
        self.reject(173,lambda e:e['fields']['cash_pay_date_announced']['evidence'].pop(0))

    def test_cash_date_not_share_credit(self):
        self.reject(165,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_unproven_action_listing_not_certified(self):
        self.reject(165,lambda e:e['fields'].update(first_trading_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_reference_not_actual_dividend(self):
        self.reject(159,lambda e:e['fields']['gross_cash_per_share'].update(value='0.4971714'))

    def test_reference_role_preserved(self):
        self.reject(154,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_employee_buyback_not_execution(self):
        self.reject(155,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))

    def test_printed_meeting_date_not_corrected(self):
        self.reject(165,lambda e:e['excluded_roles'][0].update(value='2013年5月18日'))

    def test_reference_conflict_not_erased(self):
        self.reject(166,lambda e:e.update(source_conflicts=[]))

    def test_reference_conflict_not_resolved_by_guess(self):
        self.reject(166,lambda e:e['source_conflicts'][0].update(resolved=True))

    def test_positive_bonus_not_zero(self):
        self.reject(160,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_mixed_bonus_tax_rate_not_cash_denominator(self):
        self.reject(160,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.5',over_one_month_through_one_year_inclusive='0.25',over_one_year='0')))

    def test_mixed_bonus_initial_rate_not_assumed(self):
        self.reject(160,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_bonus_face_value_not_assumed(self):
        self.reject(160,lambda e:e['tax_terms'].update(bonus_tax_basis_per_share='0.6'))

    def test_capital_transfer_not_assumed_tax_exempt(self):
        self.reject(163,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))

    def test_transfer_final_rate_not_assumed(self):
        for i in [157,163,168]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_transfer_per10_not_per_share(self):
        self.reject(168,lambda e:e['fields']['transfer_per_share'].update(value='4.00',unit_shares=1))

    def test_known_share_credit_not_omitted(self):
        self.reject(160,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_fractional_share_rule_not_erased(self):
        self.reject(163,lambda e:e.update(allocation_rounding_evidence=[]))

    def test_issuer_terms_not_real_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(172,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
