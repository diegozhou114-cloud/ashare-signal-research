"""Challenge unit, investor, tax-clock and certification boundaries of batch01."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30 import verify_event

PUB = ROOT/'reports_v3/asr_v30/batch01'


class SourceTermsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = {e['index']: e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events = {e['index']: e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self, index, mutate):
        changed = deepcopy(self.events[index]); mutate(changed)
        with self.assertRaises((AssertionError, ValueError, KeyError, TypeError)):
            verify_event(changed, self.originals[index])

    def test_complete_twenty_event_source_review(self):
        for i, event in self.events.items():
            with self.subTest(index=i):
                self.assertEqual(verify_event(event, self.originals[i]), i == 24)

    def test_per_ten_literal_is_not_per_share(self):
        self.reject(24, lambda e: e['fields']['gross_cash_per_share'].update(value='7.70'))

    def test_original_precision_and_unit_are_retained(self):
        self.reject(24, lambda e: e['fields']['gross_cash_per_share'].update(literal_amount='7.7'))
        self.reject(30, lambda e: e['fields']['gross_cash_per_share'].update(unit_shares=1))

    def test_virtual_cash_does_not_replace_real_dividend(self):
        self.reject(24, lambda e: e['fields']['gross_cash_per_share'].update(value='0.7682'))

    def test_unknown_is_not_zero(self):
        self.reject(20, lambda e: e['fields']['bonus_per_share'].update(value='0'))

    def test_transfer_denial_does_not_prove_zero_bonus(self):
        self.reject(39, lambda e: e['fields'].update(bonus_per_share=deepcopy(e['fields']['transfer_per_share'])))

    def test_share_listing_does_not_prove_credit_date(self):
        self.reject(38, lambda e: e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))

    def test_payment_date_does_not_equal_ex_date_by_default(self):
        self.reject(26, lambda e: e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))

    def test_exact_quote_offsets_are_checked(self):
        self.reject(36, lambda e: e['fields']['gross_cash_per_share']['evidence'][0].update(start=0))

    def test_a_share_role_is_required(self):
        self.reject(35, lambda e: e['fields']['gross_cash_per_share'].update(share_class='H'))

    def test_initial_five_percent_is_not_zero(self):
        self.reject(22, lambda e: e['tax_terms'].update(initial_withholding_rate='0'))

    def test_mixed_bonus_initial_cash_is_not_cash_times_95_percent(self):
        self.reject(22, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.1425'))

    def test_legacy_long_holding_tax_is_not_exempt(self):
        self.reject(28, lambda e: e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_qfii_cash_is_not_personal_initial_cash(self):
        self.reject(30, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.1044'))

    def test_restricted_cash_is_not_unrestricted_personal_cash(self):
        self.reject(32, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.09892'))

    def test_restricted_only_tax_page_cannot_certify_personal_bands(self):
        def mutate(e):
            d = e['documents'][0]; p = d['pages'][2]
            e['tax_terms']['evidence'] = [dict(announcement_id=d['announcement_id'], source_file=d['source_file'], source_sha256=d['source_sha256'], page=3, start=0, end=len(p['text']), quote=p['text'])]
        self.reject(32, mutate)

    def test_derived_initial_rate_is_not_a_literal_statement(self):
        self.reject(42, lambda e: e['tax_terms'].update(initial_withholding_basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'))

    def test_final_net_cash_does_not_replace_initial_payment(self):
        self.reject(33, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.0776'))

    def test_final_net_cash_needs_its_own_tax_band_arithmetic(self):
        self.reject(33, lambda e: e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.0873'))

    def test_derived_cash_cannot_claim_to_be_announced_literal(self):
        self.reject(24, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.77'))

    def test_tax_liability_is_not_cash_dividend(self):
        self.reject(34, lambda e: e['fields']['gross_cash_per_share'].update(value='0.32'))

    def test_unknown_bonus_tax_basis_stays_unknown(self):
        self.reject(22, lambda e: e['tax_terms'].update(bonus_tax_basis_per_share='0.5'))

    def test_capital_transfer_label_does_not_imply_tax_exemption(self):
        self.reject(38, lambda e: e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))

    def test_source_warning_cannot_disappear_or_be_corrected(self):
        self.reject(32, lambda e: e.update(source_conflicts=[]))
        self.reject(32, lambda e: e['source_conflicts'][0].update(original_inclusion='50%'))

    def test_supplementary_issue_price_cannot_be_current_distribution(self):
        self.reject(41, lambda e: e.update(implementation_source_id='1202562273'))

    def test_excluded_financing_or_reference_roles_cannot_disappear(self):
        for i in [22, 24, 28, 31, 34, 35, 41]:
            with self.subTest(index=i):
                self.reject(i, lambda e: e.update(excluded_roles=[]))

    def test_partial_event_cannot_promote_to_complete(self):
        self.reject(39, lambda e: e.update(issuer_terms_complete=True))

    def test_explicit_zero_dates_need_both_zero_clauses(self):
        self.reject(24, lambda e: e['fields']['bonus_per_share'].update(value=None, status='UNKNOWN', reason='unknown', evidence=[]))

    def test_source_clauses_cannot_post_or_qualify_model(self):
        for key in ['actual_account_allocation_verified', 'actual_tax_payment_verified', 'books_posted', 'new_pnl_computed', 'full_strategy_replay_qualified']:
            with self.subTest(key=key):
                self.reject(24, lambda e: e.update({key: True}))


if __name__ == '__main__':
    unittest.main()
