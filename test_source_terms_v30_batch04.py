"""Reject financially wrong units, investor categories, dates and corrections."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch04 import verify_event

PUB=ROOT/'reports_v3/asr_v30/batch04'


class Batch04Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals={e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events={e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e=deepcopy(self.events[i]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.originals[i])

    def test_fixed_twenty_events(self):
        self.assertEqual(list(self.events),list(range(88,108)))
        for i,e in self.events.items():
            with self.subTest(index=i):self.assertFalse(verify_event(e,self.originals[i]))

    def test_per10_cash_not_per_share(self):
        self.reject(98,lambda e:e['fields']['gross_cash_per_share'].update(value='4.8',unit_shares=1))

    def test_per10_transfer_not_per_share(self):
        self.reject(99,lambda e:e['fields']['transfer_per_share'].update(value='4',unit_shares=1))

    def test_literal_precision_preserved(self):
        self.reject(96,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.188'))

    def test_unknown_bonus_not_zero(self):
        self.reject(93,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_generic_credit_not_date(self):
        self.reject(103,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))

    def test_listing_not_ex_date(self):
        self.reject(93,lambda e:e['fields']['first_trading_date_announced'].update(value=e['ex_date']))

    def test_payment_not_listing(self):
        self.reject(98,lambda e:e['fields']['cash_pay_date_announced'].update(value=e['fields']['first_trading_date_announced']['value']))

    def test_share_date_not_payment(self):
        self.reject(100,lambda e:e['fields']['first_trading_date_announced'].update(value=e['fields']['cash_pay_date_announced']['value']))

    def test_reference_cash_not_actual(self):
        for i,v in [(98,'0.47821'),(99,'0.1999'),(106,'0.7983')]:
            with self.subTest(index=i):self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value=v))

    def test_reference_transfer_not_actual(self):
        self.reject(106,lambda e:e['fields']['transfer_per_share'].update(value='0.3992'))

    def test_reference_role_preserved(self):
        self.reject(99,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_insider_fraction_not_account_rounding(self):
        self.reject(93,lambda e:e['allocation_rounding_evidence'].extend(e['excluded_roles'][0]['evidence']))

    def test_notice_not_implementation(self):
        self.reject(99,lambda e:e.update(implementation_source_id='1206319868'))

    def test_convertible_not_stock_status(self):
        self.reject(100,lambda e:e['excluded_roles'][0].update(role='STOCK_SUSPENSION'))

    def test_derived_tax_not_direct(self):
        self.reject(91,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_direct_tax_not_derived(self):
        self.reject(104,lambda e:e['tax_terms'].update(final_rates_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'))

    def test_no_upfront_not_final_exemption(self):
        self.reject(105,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0'))

    def test_final_band_amount_not_initial(self):
        self.reject(100,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.416'))

    def test_qfii_not_personal_initial(self):
        self.reject(104,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.04184'))

    def test_initial_literal_not_reformatted(self):
        for i,v in [(91,'0.8'),(96,'0.188'),(102,'0.3'),(105,'0.1')]:
            with self.subTest(index=i):self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=v))

    def test_final_tax_bands_not_swapped(self):
        self.reject(100,lambda e:e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.468'))

    def test_capital_exemption_needs_clause(self):
        self.reject(99,lambda e:e['tax_terms']['capital_transfer_tax_evidence'].clear())

    def test_capital_exemption_not_inferred(self):
        self.reject(98,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))

    def test_corrected_tax_source_not_original(self):
        self.reject(103,lambda e:e['tax_terms'].update(source_id='1208002176'))

    def test_correction_chain_not_deleted(self):
        self.reject(103,lambda e:e['source_corrections'].clear())

    def test_original_amount_not_rewritten(self):
        self.reject(103,lambda e:e['source_corrections'][0].update(original_literal='0.45'))

    def test_corrected_connect_amount_not_personal(self):
        self.reject(103,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.45'))

    def test_correction_not_signal_pit_certification(self):
        self.reject(103,lambda e:e['source_corrections'][0].update(correction_publication_time_verified=True))

    def test_partial_not_issuer_complete(self):
        self.reject(99,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))

    def test_source_not_settlement_or_strategy(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k):self.reject(103,lambda e:e.update({k:True}))


if __name__=='__main__':unittest.main()
