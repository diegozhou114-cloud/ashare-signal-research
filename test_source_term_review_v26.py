"""Reject plausible entitlement corruption at the independent evidence gate."""
import copy
import unittest
from audit_term_review_v26 import load,verify_event,verify_clock


class SourceTermsGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original={e['index']:e for e in load('reports_v3/asr_v26/stage1_visual_pack.json')}
        cls.review={e['index']:e for e in load('reports_v3/asr_v26/stage1_source_review.json')['events']}

    def reject(self,index,mutate):
        e=copy.deepcopy(self.review[index]);mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError)):
            verify_event(e,self.original[index])

    def test_all11_reviewed_sources_validate(self):
        for i,e in self.review.items():
            with self.subTest(index=i):verify_event(e,self.original[i])

    def test_per10_cash_cannot_become_per1(self):
        self.reject(117,lambda e:e['fields']['gross_cash_per_share'].update(unit_shares=1,value='2'))

    def test_net_amount_cannot_replace_gross(self):
        self.reject(84,lambda e:e['fields']['gross_cash_per_share'].update(value='0.2546'))

    def test_virtual_ex_price_cash_cannot_replace_actual(self):
        self.reject(141,lambda e:e['fields']['gross_cash_per_share'].update(value='0.099916'))

    def test_absence_is_not_zero(self):
        self.reject(21,lambda e:e['fields']['gross_cash_per_share'].update(value='0'))

    def test_fake_explicit_zero_is_not_approved(self):
        self.reject(23,lambda e:e['fields']['bonus_per_share'].update(value='0',status='SOURCE_VERIFIED_ISSUER_TERMS_ONLY',evidence=[]))

    def test_listing_cannot_supply_credit(self):
        self.reject(60,lambda e:e['fields'].update(share_credit_date_announced=copy.deepcopy(e['fields']['first_trading_date_announced'])))

    def test_a_share_date_cannot_use_b_share_payment(self):
        self.reject(60,lambda e:e['fields']['cash_pay_date_announced'].update(value='2021-06-24'))

    def test_b_share_cash_currency_is_rejected(self):
        self.reject(60,lambda e:e['fields']['gross_cash_per_share'].update(share_class='B'))

    def test_tax_derivation_cannot_be_called_announced(self):
        self.reject(117,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_supplement_cannot_silently_change(self):
        self.reject(141,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='0.01'))

    def test_final_tax_rate_must_follow_original_basis(self):
        self.reject(117,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0.05'))

    def test_legacy_long_term_tax_is_not_modern_zero(self):
        self.reject(84,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_unknown_terms_cannot_be_whole_event_approval(self):
        self.reject(124,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))

    def test_issuer_terms_do_not_certify_account_receipt(self):
        self.reject(141,lambda e:e.update(actual_account_allocation_verified=True))

    def test_issuer_terms_do_not_post_a_ledger(self):
        self.reject(141,lambda e:e.update(books_posted=True))

    def test_quote_offset_corruption_is_rejected(self):
        self.reject(37,lambda e:e['fields']['gross_cash_per_share']['evidence'][1].update(start=1))

    def test_supplementary_source_cannot_be_dropped(self):
        self.reject(202,lambda e:e['documents'].pop())

    def test_foreign_tax_scope_is_rejected(self):
        self.reject(141,lambda e:e['tax_terms'].update(investor_scope='QFII'))

    def test_single_digit_adjacent_table_dates_keep_cell_boundaries(self):
        e=self.review[60];docs={d['announcement_id']:d for d in e['documents']}
        for k in ['cash_pay_date_announced','first_trading_date_announced']:
            verify_clock(k,e['fields'][k],e,docs)
        self.assertEqual(e['fields']['cash_pay_date_announced']['value'],'2021-06-09')
        self.assertEqual(e['fields']['first_trading_date_announced']['value'],'2021-06-10')

    def test_before_freeze_metadata_amendment_preserved_numbers(self):
        initial=load('reports_v3/asr_v26/stage1_source_review_initial.json')
        actual=load('reports_v3/asr_v26/stage1_source_review.json')
        for e in actual['events']:
            e['tax_terms'].pop('initial_withholding_basis');e['tax_terms'].pop('final_rates_basis')
        self.assertEqual(actual,initial)


if __name__=='__main__':unittest.main()
