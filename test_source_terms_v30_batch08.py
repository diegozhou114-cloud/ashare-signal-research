"""Reject financially different interpretations of the eighth source batch."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch08 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch08'


class Batch08Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError,StopIteration)):
            verify_event(e,self.originals[i])

    def test_fixed_twenty_events(self):
        self.assertEqual(list(self.events),list(range(174,188))+list(range(189,195)))
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertEqual(verify_event(e,self.originals[i]),i in [175,176,177,179,180,181,182,184])

    def test_per10_cash_not_per_share(self):
        self.reject(176,lambda e:e['fields']['gross_cash_per_share'].update(value='3.00',unit_shares=1))

    def test_final_cash_precision_not_proposal(self):
        self.reject(175,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='2.70'))

    def test_final_transfer_precision_not_proposal(self):
        self.reject(194,lambda e:e['fields']['transfer_per_share'].update(literal_amount='5'))

    def test_known_cash_not_omitted(self):
        self.reject(174,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_cross_page_cash_needs_both_fragments(self):
        for index in [0,1]:
            with self.subTest(fragment=index):self.reject(182,lambda e:e['fields']['gross_cash_per_share']['evidence'].pop(index))

    def test_cross_page_method_preserved(self):
        self.reject(182,lambda e:e['fields']['gross_cash_per_share'].update(method='EXPLICIT_PER_UNIT'))

    def test_known_zero_not_unknown(self):
        self.reject(180,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_table_blank_not_bonus_zero(self):
        self.reject(193,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_unchanged_capital_not_explicit_zero(self):
        self.reject(186,lambda e:e['fields']['transfer_per_share'].update(value='0'))

    def test_personal_initial_not_synthesized(self):
        for i in [174,175,176,179,180,181,182,184,187,190]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=e['fields']['gross_cash_per_share']['value']))

    def test_initial_literal_precision(self):
        self.reject(186,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.475'))

    def test_qfii_not_personal_initial(self):
        self.reject(192,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.27'))

    def test_supplement_not_direct_final_rate(self):
        self.reject(175,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_supplement_units_not_per_share(self):
        self.reject(184,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_supplement_precision(self):
        self.reject(180,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.012'))

    def test_interrupted_medium_tax_not_small_band(self):
        self.reject(194,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(over_one_month_through_one_year_inclusive='0.160000'))

    def test_interrupted_tax_evidence_not_shortened(self):
        self.reject(194,lambda e:e['tax_terms']['evidence'].pop(1))

    def test_old_no_supplement_keeps_initial_five_percent(self):
        for i in [178,186]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_initial_five_percent_not_zero(self):
        for i in [178,183,186,193]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_cash_date_not_application_date(self):
        self.reject(190,lambda e:e['fields']['cash_pay_date_announced'].update(value='2018-03-29'))

    def test_cash_date_not_printed_signature(self):
        self.reject(181,lambda e:e['fields']['cash_pay_date_announced'].update(value='2021-06-06'))

    def test_known_share_credit_not_omitted(self):
        self.reject(191,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_cash_date_not_unproven_share_credit(self):
        self.reject(192,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_reference_not_actual_cash(self):
        self.reject(182,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1794179'))

    def test_reference_role_not_erased(self):
        self.reject(184,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_option_price_not_account_execution(self):
        self.reject(176,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))

    def test_employee_collection_not_ordinary_account(self):
        self.reject(178,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))

    def test_template_not_connect_eligibility(self):
        self.reject(181,lambda e:e['excluded_roles'][0].update(role='VERIFIED_STOCK_CONNECT_ELIGIBILITY'))

    def test_restricted_self_payment_not_ordinary_account(self):
        self.reject(187,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))

    def test_h_share_notice_not_a_share_payment(self):
        self.reject(192,lambda e:e['excluded_roles'][0].update(role='A_SHARE_PAYMENT'))

    def test_grant_price_not_account_execution(self):
        self.reject(194,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))

    def test_eps_denominator_not_account_allocation(self):
        self.reject(194,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_ALLOCATION'))

    def test_printed_date_conflicts_not_erased(self):
        for i in [181,190]:
            with self.subTest(index=i):self.reject(i,lambda e:e.update(source_conflicts=[]))

    def test_printed_date_not_silently_corrected(self):
        self.reject(190,lambda e:e['source_conflicts'][0].update(values=['2019年03月29日','2019年04月09日'],resolved=True))

    def test_capital_transfer_tax_not_assumed_exempt(self):
        self.reject(183,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))

    def test_transfer_final_rates_not_assumed(self):
        for i in [183,190,191,193,194]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_transfer_per10_not_per_share(self):
        self.reject(190,lambda e:e['fields']['transfer_per_share'].update(value='7',unit_shares=1))

    def test_fractional_allocation_rule_not_erased(self):
        self.reject(191,lambda e:e.update(allocation_rounding_evidence=[]))

    def test_issuer_terms_not_real_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(184,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
