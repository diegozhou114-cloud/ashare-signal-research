"""Reject wrong event identity, units, investor scope and settlement promotions."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch09 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch09'


class Batch09Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError,StopIteration)):
            verify_event(e,self.originals[i])

    def test_fixed_eighteen_events_and_nine_complete(self):
        self.assertEqual(list(self.events),[195,196,197,198,199,200,201,203,204,205,206,208,209,210,211,213,214,215])
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertEqual(verify_event(e,self.originals[i]),i in [195,196,197,203,206,208,209,210,211])

    def test_per10_cash_not_per_share(self):
        self.reject(214,lambda e:e['fields']['gross_cash_per_share'].update(value='37.000000',unit_shares=1))

    def test_final_cash_precision_not_proposal(self):
        self.reject(200,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.40'))

    def test_final_transfer_precision_not_proposal(self):
        self.reject(214,lambda e:e['fields']['transfer_per_share'].update(literal_amount='4.9'))

    def test_known_cash_not_omitted(self):
        self.reject(201,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_known_zero_not_unknown(self):
        self.reject(195,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_missing_zero_not_invented(self):
        self.reject(200,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_mixed_action_explicit_bonus_zero_not_unknown(self):
        self.reject(214,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_unannounced_personal_initial_not_synthesized(self):
        self.reject(196,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.6'))

    def test_initial_literal_precision(self):
        self.reject(199,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='5.70'))

    def test_other_investor_net_not_corrected_by_guess(self):
        self.reject(196,lambda e:e['excluded_roles'][0].update(value='5.4'))

    def test_other_investor_net_not_personal_initial(self):
        self.reject(196,lambda e:e['excluded_roles'][0].update(role='PERSONAL_INITIAL_NET_CASH'))

    def test_supplement_not_direct_final_rate(self):
        self.reject(203,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_supplement_precision(self):
        self.reject(209,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.20'))

    def test_supplement_units_not_per_share(self):
        self.reject(210,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))

    def test_initial_five_percent_not_zero(self):
        for i in [198,199,205]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_mixed_transfer_final_rates_not_assumed(self):
        for i in [198,199,205,213,214,215]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))

    def test_capital_transfer_tax_not_assumed_exempt(self):
        self.reject(214,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))

    def test_other_period_date_not_current_payment(self):
        self.reject(211,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-05-28'))

    def test_other_period_dividend_not_current_cash(self):
        self.reject(211,lambda e:e['fields']['gross_cash_per_share'].update(value='0.12',literal_amount='1.20'))

    def test_supplementary_not_implementation(self):
        self.reject(211,lambda e:e.update(implementation_source_id='1225466697'))

    def test_asset_purchase_price_not_account_execution(self):
        self.reject(211,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))

    def test_reference_not_actual_cash(self):
        self.reject(195,lambda e:e['fields']['gross_cash_per_share'].update(value='0.0984427'))

    def test_reference_role_not_erased(self):
        self.reject(211,lambda e:e['excluded_roles'][2].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_cash_date_not_unproven_share_credit(self):
        self.reject(200,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_employee_unlock_not_distribution_listing(self):
        self.reject(213,lambda e:e['fields']['first_trading_date_announced'].update(value='2019-06-21'))

    def test_employee_unlock_not_current_allocation(self):
        self.reject(213,lambda e:e['excluded_roles'][2].update(role='ACCOUNT_ALLOCATION'))

    def test_known_share_credit_not_omitted(self):
        self.reject(205,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))

    def test_associated_documents_not_dropped(self):
        for i in [211,213]:
            with self.subTest(index=i):self.reject(i,lambda e:e['documents'].pop(0))

    def test_total_capital_conflict_not_erased(self):
        self.reject(197,lambda e:e.update(source_conflicts=[]))

    def test_total_capital_conflict_not_resolved_by_guess(self):
        self.reject(197,lambda e:e['source_conflicts'][0].update(values=['560,906,569','560,906,569'],resolved=True))

    def test_restricted_self_payment_not_ordinary_account(self):
        self.reject(209,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))

    def test_convertible_conversion_price_not_account_execution(self):
        self.reject(197,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))

    def test_eps_denominator_not_account_allocation(self):
        self.reject(198,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_ALLOCATION'))

    def test_cross_page_rounding_evidence_not_shortened(self):
        for fragment in [0,1]:
            with self.subTest(fragment=fragment):self.reject(214,lambda e:e['allocation_rounding_evidence'].pop(fragment))

    def test_fractional_rule_not_erased(self):
        self.reject(213,lambda e:e.update(allocation_rounding_evidence=[]))

    def test_table_rounding_not_custody_rule(self):
        self.reject(214,lambda e:e['excluded_roles'][2].update(role='ACCOUNT_ALLOCATION_ROUNDING'))

    def test_employee_cancellation_not_custody_allocation(self):
        self.reject(214,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_ALLOCATION'))

    def test_per10_transfer_not_per_share(self):
        self.reject(215,lambda e:e['fields']['transfer_per_share'].update(value='5',unit_shares=1))

    def test_issuer_terms_not_real_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(211,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
