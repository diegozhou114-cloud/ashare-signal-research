"""Second-batch financial boundaries, including ambiguous and missing clauses."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch02 import verify_event

PUB = ROOT/'reports_v3/asr_v30/batch02'


class Batch02Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = {e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events = {e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e = deepcopy(self.events[i]); mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.originals[i])

    def test_all_twenty_sources(self):
        for i,e in self.events.items():
            with self.subTest(index=i): self.assertEqual(verify_event(e,self.originals[i]),i in [48,53,58])

    def test_per10_cash_not_per_share(self):
        self.reject(52,lambda e:e['fields']['gross_cash_per_share'].update(value='3.30'))

    def test_original_literal_precision(self):
        self.reject(52,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='3.3'))

    def test_shared_per10_transfer_unit(self):
        self.reject(43,lambda e:e['fields']['transfer_per_share'].update(value='10',unit_shares=1))

    def test_bonus_and_capital_are_separate(self):
        self.reject(50,lambda e:e['fields'].update(bonus_per_share=deepcopy(e['fields']['transfer_per_share'])))

    def test_unknown_is_not_zero(self):
        self.reject(45,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_cross_page_zero_requires_whole_clause(self):
        self.reject(53,lambda e:e['fields']['bonus_per_share']['evidence'].pop())

    def test_cash_only_zero_not_template(self):
        self.reject(58,lambda e:e['fields']['bonus_per_share']['evidence'].clear())

    def test_b_share_cash_not_a_share(self):
        self.reject(47,lambda e:e['fields']['gross_cash_per_share'].update(value='0.147119'))

    def test_b_share_payment_not_a_share(self):
        self.reject(56,lambda e:e['fields']['cash_pay_date_announced'].update(value='2018-06-29'))

    def test_virtual_reference_not_actual_cash(self):
        for i,v in [(53,'0.0992'),(58,'0.098')]:
            with self.subTest(index=i): self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value=v))

    def test_actual_payment_not_ex_date(self):
        self.reject(52,lambda e:e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))

    def test_listing_not_credit(self):
        self.reject(50,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))

    def test_original_credit_date_not_corrected(self):
        self.reject(44,lambda e:e['fields']['share_credit_date_announced'].update(value=e['ex_date']))

    def test_credit_warning_preserved(self):
        self.reject(44,lambda e:e.update(source_conflicts=[]))

    def test_missing_final_tax_not_filled_from_policy(self):
        self.reject(44,lambda e:e['tax_terms'].update(final_rates=deepcopy(self.events[43]['tax_terms']['final_rates'])))

    def test_derived_tax_not_direct_literal(self):
        self.reject(46,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_legacy_long_tax_not_zero(self):
        self.reject(49,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_legacy_initial_withholding_not_zero(self):
        self.reject(43,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_mixed_bonus_cash_not_times95(self):
        self.reject(50,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.057'))

    def test_qfii_net_not_personal_initial(self):
        self.reject(45,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.099'))

    def test_institutional_amount_not_personal_literal(self):
        for i,v in [(47,'1.00'),(56,'0.56')]:
            with self.subTest(index=i): self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=v))

    def test_tax_table_amount_not_dividend(self):
        self.reject(55,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1'))

    def test_per_share_supplement_not_divided_by10(self):
        self.reject(55,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='0.01'))

    def test_final_net_not_initial(self):
        self.reject(62,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.02'))

    def test_final_tax_bands_not_swapped(self):
        self.reject(62,lambda e:e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.0225'))

    def test_capital_label_not_tax_exemption(self):
        self.reject(43,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))

    def test_bonus_tax_basis_not_assumed(self):
        self.reject(50,lambda e:e['tax_terms'].update(bonus_tax_basis_per_share='0.1'))

    def test_offsets_and_share_class(self):
        self.reject(48,lambda e:e['fields']['gross_cash_per_share']['evidence'][0].update(start=0))
        self.reject(48,lambda e:e['fields']['gross_cash_per_share'].update(share_class='B'))

    def test_source_review_does_not_certify_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k): self.reject(48,lambda e:e.update({k:True}))


if __name__ == '__main__':
    unittest.main()
