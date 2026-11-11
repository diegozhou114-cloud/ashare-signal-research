"""Financial counterexamples for old initial deductions and per10 supplements."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch05 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch05'


class Batch05Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.originals[i])

    def test_twenty_fixed_events(self):
        self.assertEqual(list(self.events),[108,109,110,111,112,115,116,118,119,120,121,122,123,125,126,127,128,129,130,131])
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertEqual(verify_event(e,self.originals[i]),i in [109,111,112,116,118,122,127])

    def test_per10_cash_not_per_share(self):
        self.reject(111,lambda e:e['fields']['gross_cash_per_share'].update(value='1.450',unit_shares=1))

    def test_final_precision_not_proposal_precision(self):
        self.reject(127,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.50'))

    def test_known_cash_not_omitted(self):
        self.reject(131,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_known_zero_not_omitted(self):
        self.reject(116,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_unknown_bonus_not_zero(self):
        self.reject(126,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_supplement_not_final_rates_literal(self):
        self.reject(112,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_direct_rates_not_derived(self):
        self.reject(109,lambda e:e['tax_terms'].update(final_rates_basis='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'))

    def test_supplement_per10_not_per_share(self):
        self.reject(131,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='4.102'))

    def test_supplement_units_preserved(self):
        self.reject(112,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_supplement_precision_preserved(self):
        self.reject(127,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.1'))

    def test_initial_precision_preserved(self):
        self.reject(129,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='4.275'))

    def test_qfii_not_personal_initial(self):
        self.reject(111,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.1305'))

    def test_calculated_initial_not_announced(self):
        for i in [108,111,112,116,118,119,122,127,128,130,131]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=e['fields']['gross_cash_per_share']['value']))

    def test_initial_tax_five_not_zero(self):
        self.reject(115,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_no_supplement_not_final_exempt(self):
        for i in [115,120,121,123,126,129]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_supplement_bands_not_swapped(self):
        self.reject(121,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='0.005'))

    def test_upfront_not_final_tax(self):
        self.reject(125,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0'))

    def test_a_share_payment_not_b_share(self):
        self.reject(115,lambda e:e['fields']['cash_pay_date_announced'].update(value='2015-06-09'))

    def test_second_b_share_payment_not_a_share(self):
        self.reject(125,lambda e:e['fields']['cash_pay_date_announced'].update(value='2022-07-12'))

    def test_cross_page_payment_not_credit(self):
        self.reject(118,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_reference_not_actual_cash(self):
        self.reject(122,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1689969'))

    def test_same_rounded_reference_still_separate(self):
        self.reject(109,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_financing_not_dividend(self):
        self.reject(111,lambda e:e['fields']['gross_cash_per_share'].update(value='11.63'))

    def test_convertible_not_stock_status(self):
        self.reject(122,lambda e:e['excluded_roles'][1].update(role='STOCK_SUSPENSION'))

    def test_cancelled_report_not_dividend_correction(self):
        self.reject(123,lambda e:e['excluded_roles'][0].update(role='DIVIDEND_CORRECTION'))

    def test_ownership_supplement_not_dividend_correction(self):
        self.reject(123,lambda e:e['source_corrections'].append(dict(kind='DIVIDEND_CORRECTION')))

    def test_buyback_cap_not_execution(self):
        self.reject(127,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))

    def test_supplement_does_not_replace_implementation(self):
        self.reject(115,lambda e:e.update(implementation_source_id='1201127605'))

    def test_prior_zero_clause_not_current_certification(self):
        self.reject(110,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))

    def test_partial_zero_not_complete(self):
        self.reject(126,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))

    def test_issuer_terms_not_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(109,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
