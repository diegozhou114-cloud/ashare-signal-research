"""Financial-boundary and corruption tests for the frozen second source review."""
from copy import deepcopy
import json
import unittest

from audit_term_stage2_v26 import PUB, verify_stage2_event, ratio_stage2, tax_stage2


class Stage2ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = json.loads((PUB/'visual_pack.json').read_text())
        cls.events = json.loads((PUB/'source_review.json').read_text())['events']

    def reject(self, index, mutate):
        e = deepcopy(self.events[index]); mutate(e)
        with self.assertRaises((AssertionError, ValueError, KeyError)):
            verify_stage2_event(e, self.originals[index])

    def test_all_twenty_frozen_reviews_validate(self):
        for original, event in zip(self.originals, self.events):
            with self.subTest(index=event['index']):
                verify_stage2_event(event, original)

    def test_per_ten_cash_is_not_per_share_literal(self):
        self.reject(4, lambda e: e['fields']['gross_cash_per_share'].update(value='2.5'))

    def test_unit_metadata_must_match_source(self):
        self.reject(9, lambda e: e['fields']['gross_cash_per_share'].update(unit_shares=1))

    def test_original_numeric_precision_retained(self):
        self.reject(8, lambda e: e['fields']['gross_cash_per_share'].update(literal_amount='0.3'))

    def test_unknown_cannot_silently_contain_zero(self):
        self.reject(0, lambda e: e['fields']['bonus_per_share'].update(value='0'))

    def test_template_condition_is_not_explicit_zero(self):
        e = deepcopy(self.events[0]); documents = {d['announcement_id']: d for d in e['documents']}
        f = deepcopy(e['fields']['gross_cash_per_share'])
        f.update(value='0', literal_amount='0', method='EXPLICIT_NEGATIVE')
        with self.assertRaises(AssertionError):
            ratio_stage2('bonus_per_share', f, documents, e['implementation_source_id'])

    def test_transfer_denial_cannot_prove_zero_bonus(self):
        self.reject(10, lambda e: e['fields'].update(bonus_per_share=deepcopy(e['fields']['transfer_per_share'])))

    def test_bonus_and_capital_transfer_cannot_be_combined(self):
        self.reject(7, lambda e: e['fields']['transfer_per_share'].update(value='0.6'))

    def test_cross_page_capital_amount_is_not_adjustable(self):
        self.reject(7, lambda e: e['fields']['transfer_per_share'].update(literal_amount='0.40'))

    def test_exact_source_offsets_enforced(self):
        self.reject(0, lambda e: e['fields']['gross_cash_per_share']['evidence'][0].update(start=1))

    def test_cash_date_cannot_be_replaced_by_ex_date(self):
        self.reject(4, lambda e: e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))

    def test_listing_date_cannot_be_used_as_share_credit(self):
        self.reject(6, lambda e: e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))

    def test_a_share_ratio_cannot_be_relabelled_h_share(self):
        self.reject(2, lambda e: e['fields']['gross_cash_per_share'].update(share_class='H'))

    def test_h_share_tax_clause_cannot_certify_a_share_tax(self):
        e = deepcopy(self.events[2]); doc = e['documents'][0]; text = doc['pages'][3]['text']
        old = e['tax_terms']['evidence'][0]
        e['tax_terms']['evidence'] = [dict(old, page=4, start=0, end=len(text), quote=text)]
        with self.assertRaises(AssertionError):
            tax_stage2(e, {doc['announcement_id']: doc})

    def test_legacy_initial_five_percent_is_not_modern_zero(self):
        self.reject(4, lambda e: e['tax_terms'].update(initial_withholding_rate='0'))

    def test_legacy_over_year_final_rate_is_not_exempt(self):
        self.reject(19, lambda e: e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_derived_rates_cannot_claim_direct_announcement(self):
        self.reject(11, lambda e: e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_unexpanded_policy_citation_cannot_fill_short_bands(self):
        self.reject(12, lambda e: e['tax_terms'].update(final_rates={'one_month_inclusive': '0.2', 'over_one_month_through_one_year_inclusive': '0.1', 'over_one_year': '0.05'}))

    def test_mixed_bonus_initial_cash_is_not_cash_times_ninetyfive_percent(self):
        self.reject(17, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.095'))

    def test_mixed_bonus_tax_base_is_not_invented(self):
        self.reject(7, lambda e: e['tax_terms'].update(bonus_tax_basis_per_share='0.2'))

    def test_cash_only_supplement_cannot_override_unknown_bonus_tax(self):
        self.reject(17, lambda e: e['tax_terms'].update(supplement_per_share_derived={'one_month_inclusive': '0.015'}))

    def test_capital_exemption_needs_its_own_clause(self):
        self.reject(16, lambda e: e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))

    def test_unrelated_shareholder_document_cannot_be_implementation(self):
        self.reject(18, lambda e: e.update(implementation_source_id='1203246759'))

    def test_unrelated_document_exclusion_cannot_disappear(self):
        self.reject(18, lambda e: e.update(excluded_roles=[]))

    def test_issuer_arithmetic_conflict_cannot_disappear(self):
        self.reject(17, lambda e: e.update(source_conflicts=[]))

    def test_issuer_arithmetic_typo_cannot_be_silently_corrected(self):
        self.reject(17, lambda e: e['source_conflicts'][0].update(original_bonus_count='299248662'))

    def test_random_fraction_allocation_is_not_account_evidence(self):
        self.reject(9, lambda e: e.update(actual_account_allocation_verified=True))

    def test_source_review_cannot_approve_complete_event(self):
        self.reject(0, lambda e: e.update(issuer_terms_complete=True))

    def test_issuer_tax_clause_cannot_certify_account_payment(self):
        self.reject(2, lambda e: e['tax_terms'].update(account_tax_deduction_verified=True))

    def test_source_review_cannot_post_books_or_pnl(self):
        for key in ['books_posted', 'new_pnl_computed', 'full_strategy_replay_qualified']:
            with self.subTest(key=key):
                self.reject(7, lambda e: e.update({key: True}))


if __name__ == '__main__':
    unittest.main()
