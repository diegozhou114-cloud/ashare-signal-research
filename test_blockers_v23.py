"""Precision, multi-blocker, unknown-allocation and audit-tamper regressions."""
from copy import deepcopy
from decimal import Decimal as D
import json
import unittest

import pandas as pd

from asr_reference_ingest import ROOT
from asr_blockers_v23 import amount_check, literal, tax_diagnostics, share_bounds, diagnose, overlay
from audit_asr_blockers_v23 import check_tax, check_bounds, initial_net389, adjusted_transfer385, original_metadata

REVIEW = json.loads((ROOT/'research/asr_v23_reviewed_blockers.json').read_text())
EVENTS = {e['symbol']:e for e in REVIEW['events']}


class BlockerDiagnostics(unittest.TestCase):
    def test_primary_net_parser_uses_tax_context(self):
        text = '每股派发现金红利0.16元。先按5%税率代扣个人所得税，每股派发现金红利0.152元'
        self.assertEqual(initial_net389(text),'0.152')

    def test_transfer_parser_uses_adjusted_scheme(self):
        text = '原方案向全体股东每10股转增10股。同时，以资本公积金向全体股东每10股转增9.989711股'
        self.assertEqual(adjusted_transfer385(text),'9.989711')

    def test_legacy_metadata_serialization_retains_raw_residual(self):
        residual=original_metadata('7.9720200000000006',7.97202,'7.97202')
        self.assertEqual(residual,D('0.0000000000000006'))

    def test_legacy_metadata_serialization_rejects_changed_price(self):
        with self.assertRaises(AssertionError): original_metadata('7.9720200000000006',7.97202,'7.97203')

    def test_published_net_within_precision(self):
        result = tax_diagnostics(EVENTS['sz002385']['published_terms'],REVIEW['legacy_rates'],400)
        rows = {r['field']:r for r in result['published_comparisons']}
        self.assertTrue(rows['upfront_net']['within_half_last_unit'])
        self.assertEqual(D(rows['upfront_net']['residual_per_share']),D('.00000004'))
        self.assertEqual(D(rows['upfront_net']['half_last_unit_per_share']),D('.00000005'))

    def test_short_conflict_does_not_get_rounded_away(self):
        result = tax_diagnostics(EVENTS['sz002385']['published_terms'],REVIEW['legacy_rates'],400)
        row = next(r for r in result['published_comparisons'] if r['field'] == 'short_supplement')
        self.assertEqual(D(row['residual_publication_unit']),D('-.0000012'))
        self.assertFalse(row['within_half_last_unit'])
        self.assertFalse(result['short_using_published_net']['within_half_last_unit'])
        self.assertTrue(result['published_tax_inconsistent'])

    def test_half_last_unit_boundary_is_inclusive(self):
        self.assertTrue(amount_check('net','1.00',D('1.005'),1)['within_half_last_unit'])
        self.assertFalse(amount_check('net','1.00',D('1.0050001'),1)['within_half_last_unit'])

    def test_trailing_zeros_retain_their_precision(self):
        self.assertFalse(amount_check('net','1.000000',D('1.000001'),10)['within_half_last_unit'])
        self.assertTrue(amount_check('net','1.0',D('1.000001'),10)['within_half_last_unit'])

    def test_exponents_floats_and_nonfinite_are_not_literals(self):
        for value in ['1e-6','NaN','Infinity','-1',0.1,None,'']:
            with self.subTest(value=value),self.assertRaises(ValueError): literal(value)

    def test_invalid_publication_unit_and_quantity(self):
        for value in [0,-1,True,10.0]:
            with self.subTest(value=value),self.assertRaises(ValueError): amount_check('net','1',D(1),value)
            with self.subTest(value=value),self.assertRaises(ValueError): share_bounds(value,'1',10)

    def test_derived_tax_is_separate_from_missing_literal(self):
        event = deepcopy(EVENTS['sh600389']);old = deepcopy(event)
        result = diagnose(event,REVIEW['legacy_rates'],400)
        self.assertEqual(D(result['tax_diagnostics']['per_share']['short_supplement']),D('.024'))
        self.assertEqual(D(result['tax_diagnostics']['original_quantity_coefficients']['short_supplement']),D('9.6'))
        self.assertIsNone(event['legacy_event']['announced_short_supplement_per_old_share'])
        self.assertEqual(event,old)
        self.assertFalse(result['books_posted'])
        self.assertIsNone(result['tax_diagnostics']['actual_tax_debit_cny'])

    def test_legacy_derived_as_announced_label_is_not_repeated(self):
        event = EVENTS['sh600270']
        self.assertEqual(event['legacy_event']['announced_short_supplement_per_old_share'],'.03')
        self.assertIsNone(event['published_terms']['short_supplement'])
        result = diagnose(event,REVIEW['legacy_rates'],1400)
        self.assertEqual(result['tax_diagnostics']['source_supplement_provenance'],'DERIVED_FROM_RATE_RULE_NOT_ANNOUNCED_LITERAL')

    def test_csdc_own_fee_does_not_discharge_other_fee_blockers(self):
        event = deepcopy(EVENTS['sh600270']);event['fee_evidence']['investor_total_fee_verified'] = True
        result = diagnose(event,REVIEW['legacy_rates'],1400)
        self.assertEqual(result['blockers'],['SH_HISTORICAL_MINIMUM_FEE_UNVERIFIED','ISSUER_EXPLICIT_PAR_AMOUNT_UNVERIFIED'])

    def test_listing_date_does_not_resolve_credit_or_tax_age(self):
        result = diagnose(EVENTS['sh601599'],REVIEW['legacy_rates'],1600)
        self.assertEqual(result['blockers'],['MODERN_TRANSFER_EXACT_CREDIT_UNVERIFIED','MODERN_NEW_SHARE_TAX_AGE_UNVERIFIED'])
        self.assertIsNone(result['tax_diagnostics'])

    def test_fractional_bounds_do_not_choose_a_share_count(self):
        result = share_bounds(400,'9.989711',10)
        self.assertEqual(D(result['theoretical_added_shares']),D('399.58844'))
        self.assertEqual((result['added_share_lower'],result['added_share_upper']),(399,400))
        self.assertEqual((result['total_share_lower'],result['total_share_upper']),(799,800))
        self.assertIsNone(result['exact_allocated_shares']);self.assertIsNone(result['selected_endpoint'])

    def test_integral_contract_has_equal_bounds_without_posting(self):
        result = share_bounds(500,'10.000000',10)
        self.assertEqual((result['added_share_lower'],result['added_share_upper']),(500,500))
        self.assertFalse(result['books_posted'])

    def test_allocation_and_tax_conflict_both_reported(self):
        result = diagnose(EVENTS['sz002385'],REVIEW['legacy_rates'],500)
        self.assertEqual(len(result['blockers']),2)
        self.assertEqual(result['status'],'REJECTED')

    def test_invalid_tax_rates_rejected(self):
        rates = dict(REVIEW['legacy_rates'],upfront='.30')
        # Literal decimal syntax is itself checked before economic inequalities.
        with self.assertRaises(ValueError): tax_diagnostics(EVENTS['sh600389']['published_terms'],rates,400)
        rates['upfront']='0.30'
        with self.assertRaises(ValueError): tax_diagnostics(EVENTS['sh600389']['published_terms'],rates,400)

    def test_audit_detects_tax_coefficient_mutation(self):
        t = EVENTS['sz002385']['published_terms'];a = tax_diagnostics(t,REVIEW['legacy_rates'],400)
        a['original_quantity_coefficients']['short_supplement']='0'
        with self.assertRaises(AssertionError): check_tax(a,t,400)

    def test_audit_detects_widened_tolerance(self):
        t = EVENTS['sz002385']['published_terms'];a = tax_diagnostics(t,REVIEW['legacy_rates'],400)
        a['published_comparisons'][1]['half_last_unit']='0.000002'
        with self.assertRaises(AssertionError): check_tax(a,t,400)

    def test_audit_detects_selected_fraction_endpoint(self):
        t = EVENTS['sz002385']['published_terms'];a = share_bounds(400,t['transfer'],10)
        a['selected_endpoint']=400
        with self.assertRaises(AssertionError): check_bounds(a,t,400)

    def test_audit_detects_wrong_upper_bound(self):
        t = EVENTS['sz002385']['published_terms'];a = share_bounds(400,t['transfer'],10)
        a['total_share_upper']=799
        with self.assertRaises(AssertionError): check_bounds(a,t,400)

    def test_overlay_requires_complete_unique_scope(self):
        base = pd.read_csv(ROOT/'reports_v3/asr_v22/coverage.csv')
        spec = json.loads((ROOT/'research/asr_v23_remaining_blockers.json').read_text())
        cases = json.loads((ROOT/'reports_v3/asr_v23/cases.json').read_text())
        for changed in [cases[:-1],cases+[cases[0]]]:
            with self.assertRaises(ValueError): overlay(base,changed,spec['targets'])

    def test_diagnostic_cannot_promote_settlement_status(self):
        base = pd.read_csv(ROOT/'reports_v3/asr_v22/coverage.csv')
        spec = json.loads((ROOT/'research/asr_v23_remaining_blockers.json').read_text())
        cases = json.loads((ROOT/'reports_v3/asr_v23/cases.json').read_text());cases[0]['status']='PASS'
        with self.assertRaises(ValueError): overlay(base,cases,spec['targets'])


if __name__ == '__main__': unittest.main()
