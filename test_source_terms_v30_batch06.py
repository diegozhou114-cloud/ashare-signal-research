"""Financial counterexamples for mixed actions and source-role boundaries."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch06 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch06'


class Batch06Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError,StopIteration)):
            verify_event(e,self.originals[i])

    def test_fixed_twenty_events(self):
        self.assertEqual(list(self.events),[132,133,135,136,137,138,139,140,142,143,144,145,146,147,148,149,150,151,152,153])
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertEqual(verify_event(e,self.originals[i]),i in [132,133,138,140,148,153])

    def test_cash_per10_not_per_share(self):
        self.reject(142,lambda e:e['fields']['gross_cash_per_share'].update(value='1.50',unit_shares=1))

    def test_final_precision_not_proposal(self):
        self.reject(135,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.19'))

    def test_announced_cash_not_unknown(self):
        self.reject(136,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_known_bonus_zero_not_unknown(self):
        self.reject(153,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_unknown_bonus_not_zero(self):
        self.reject(143,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_unknown_transfer_not_zero(self):
        self.reject(136,lambda e:e['fields']['transfer_per_share'].update(value='0'))

    def test_personal_initial_not_synthesized(self):
        for i in [132,135,137,138,139,142,143,145,146,149,150,153]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=e['fields']['gross_cash_per_share']['value']))

    def test_initial_literal_precision(self):
        self.reject(140,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.30'))

    def test_general_personal_net_not_specific_initial(self):
        self.reject(152,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.018',initial_net_cash_announced_units=dict(unit_shares=10,literal_amount='0.18')))

    def test_qfii_net_not_personal_initial(self):
        self.reject(133,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.09'))

    def test_supplement_not_direct_final_rate(self):
        self.reject(138,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_supplement_units_not_per_share(self):
        self.reject(153,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_supplement_precision(self):
        self.reject(142,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.3'))

    def test_supplement_amount_not_dividend(self):
        self.reject(146,lambda e:e['fields']['gross_cash_per_share'].update(value='0.44'))

    def test_long_no_supplement_keeps_old_initial_deduction(self):
        for i in [147,151,152]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_initial_five_percent_not_zero(self):
        self.reject(152,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_a_share_cash_not_b_share_date(self):
        self.reject(133,lambda e:e['fields']['cash_pay_date_announced'].update(value='2023-07-04'))

    def test_other_b_share_cash_not_a_share(self):
        self.reject(148,lambda e:e['fields']['cash_pay_date_announced'].update(value='2016-07-11'))

    def test_cross_page_payment_cannot_omit_account_suffix(self):
        self.reject(136,lambda e:e['fields']['cash_pay_date_announced']['evidence'].pop())

    def test_cash_date_not_share_credit(self):
        self.reject(142,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_reference_not_actual_dividend(self):
        self.reject(133,lambda e:e['fields']['gross_cash_per_share'].update(value='0.096988'))

    def test_reference_role_preserved(self):
        self.reject(153,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_b_share_reference_not_a_share_cash(self):
        self.reject(133,lambda e:e['excluded_roles'][1].update(role='A_SHARE_CASH'))

    def test_fx_not_a_share_cash(self):
        self.reject(148,lambda e:e['excluded_roles'][0].update(role='A_SHARE_CASH'))

    def test_template_not_stock_connect_eligibility(self):
        self.reject(139,lambda e:e['excluded_roles'][0].update(role='VERIFIED_STOCK_CONNECT_ELIGIBILITY'))

    def test_bonus_not_capital_transfer(self):
        self.reject(144,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_source_wording_conflict_not_erased(self):
        self.reject(144,lambda e:e.update(source_conflicts=[]))

    def test_conflicted_credit_date_not_certified(self):
        self.reject(144,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_mixed_bonus_no_cash_only_40_percent(self):
        self.reject(144,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.4',over_one_month_through_one_year_inclusive='0.2',over_one_year='0')))

    def test_mixed_bonus_no_unproven_20_percent(self):
        self.reject(144,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_mixed_bonus_tax_base_not_assumed(self):
        self.reject(144,lambda e:e['tax_terms'].update(bonus_tax_basis_per_share='0.05'))

    def test_capital_transfer_tax_not_assumed_exempt(self):
        self.reject(145,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))

    def test_mixed_transfer_final_tax_not_assumed(self):
        self.reject(145,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_transfer_units_not_per_share(self):
        self.reject(145,lambda e:e['fields']['transfer_per_share'].update(value='4.000000',unit_shares=1))

    def test_share_credit_date_not_omitted(self):
        self.reject(145,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_random_fractional_allocation_rule_not_erased(self):
        self.reject(145,lambda e:e.update(allocation_rounding_evidence=[]))

    def test_issuer_terms_not_real_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(153,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
