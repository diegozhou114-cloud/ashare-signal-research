"""Challenge units, source roles, tax timing and the unavailable-source gate."""
from copy import deepcopy
import json
import unittest

from prepare_source_terms_v30 import ROOT
from asr_source_terms_v30_batch03 import verify_event

PUB = ROOT/'reports_v3/asr_v30/batch03'


class Batch03Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.originals = {e['index']:e for e in json.loads((PUB/'visual_pack.json').read_text())}
        cls.events = {e['index']:e for e in json.loads((PUB/'source_review.json').read_text())['events']}

    def reject(self,i,mutate):
        e = deepcopy(self.events[i]); mutate(e)
        with self.assertRaises((AssertionError,ValueError,KeyError,TypeError)):
            verify_event(e,self.originals[i])

    def test_fixed_twenty_events(self):
        for i,e in self.events.items():
            with self.subTest(index=i): self.assertEqual(verify_event(e,self.originals[i]),i in [74,83,85])

    def test_per10_cash_not_per_share(self):
        self.reject(78,lambda e:e['fields']['gross_cash_per_share'].update(value='3.36',unit_shares=1))

    def test_announced_cash_precision_preserved(self):
        self.reject(74,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='4.3'))

    def test_unknown_not_zero(self):
        self.reject(65,lambda e:e['fields']['bonus_per_share'].update(value='0'))

    def test_explicit_zero_needs_evidence(self):
        self.reject(74,lambda e:e['fields']['bonus_per_share']['evidence'].clear())

    def test_template_not_explicit_zero(self):
        self.reject(74,lambda e:e['fields']['bonus_per_share'].update(evidence=deepcopy(e['fields']['cash_pay_date_announced']['evidence'])))

    def test_hkd_not_cny(self):
        for v in ['2.49','2.60','5.09']:
            with self.subTest(value=v): self.reject(68,lambda e:e['fields']['gross_cash_per_share'].update(value=v))

    def test_prior_plan_not_final_implementation(self):
        self.reject(71,lambda e:e['fields']['gross_cash_per_share'].update(value='0.3587'))

    def test_implementation_not_supplementary(self):
        self.reject(71,lambda e:e.update(implementation_source_id='1221433508'))

    def test_reference_not_actual_cash(self):
        for i,v in [(83,'0.1293'),(85,'0.4896')]:
            with self.subTest(index=i): self.reject(i,lambda e:e['fields']['gross_cash_per_share'].update(value=v))

    def test_equal_reference_still_has_distinct_role(self):
        self.reject(74,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))

    def test_cash_payment_not_ex_date(self):
        self.reject(78,lambda e:e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))

    def test_listing_not_cash_date(self):
        self.reject(65,lambda e:e['fields'].update(first_trading_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))

    def test_legacy_tax_not_exemption(self):
        self.reject(66,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))

    def test_final_tax_does_not_add_initial_five_percent(self):
        self.reject(77,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0.25',over_one_month_through_one_year_inclusive='0.15'))

    def test_no_initial_withholding_not_final_exemption(self):
        self.reject(70,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0'))

    def test_initial_five_percent_not_zero(self):
        self.reject(80,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))

    def test_rounded_initial_literal_not_recomputed(self):
        for i,v in [(66,'0.266399'),(80,'0.178239')]:
            with self.subTest(index=i): self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=v))

    def test_derived_rates_not_direct_literal(self):
        self.reject(85,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))

    def test_direct_tax_not_merely_derived(self):
        self.reject(87,lambda e:e['tax_terms'].update(final_rates_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'))

    def test_missing_personal_initial_not_filled_from_institutions(self):
        for i,v in [(70,'0.392'),(71,'0.34626'),(75,'0.36'),(86,'0.29')]:
            with self.subTest(index=i): self.reject(i,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced=v))

    def test_qfii_not_personal_initial(self):
        self.reject(68,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='2.06244'))

    def test_final_net_not_initial(self):
        self.reject(82,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.368'))

    def test_final_tax_bands_not_swapped(self):
        self.reject(82,lambda e:e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.414'))

    def test_unavailable_source_not_deleted(self):
        self.reject(80,lambda e:e['documents'].pop())

    def test_unavailable_source_not_reviewed(self):
        self.reject(80,lambda e:e.update(all_associated_documents_reviewed=True))

    def test_unavailable_source_not_complete(self):
        self.reject(80,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))

    def test_unavailable_source_id_preserved(self):
        self.reject(80,lambda e:e.update(unavailable_source_ids=[]))

    def test_disclosure_anomaly_not_corrected(self):
        self.reject(80,lambda e:e['source_conflicts'][0].update(announced_disclosure='2014-06-19'))

    def test_source_does_not_certify_settlement(self):
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            with self.subTest(key=k): self.reject(74,lambda e:e.update({k:True}))


if __name__ == '__main__': unittest.main()
