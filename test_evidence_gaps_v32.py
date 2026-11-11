"""Protect evidence distinctions and the full, outcome-independent sample."""
from copy import deepcopy
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

from asr_evidence_gaps_v32 import ROOT, CLOCKS, RATIOS, build, event_gaps, flag, load_inputs, number


class EvidenceGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec, cls.inputs = load_inputs()
        cls.result = build(cls.spec, cls.inputs)

    def event_inputs(self, index):
        paths = self.spec['paths']
        progress = deepcopy(self.inputs[paths['progress']][index])
        candidate = deepcopy(self.inputs[paths['events']][index])
        review = deepcopy(next(e for e in self.inputs[progress['source_review']]['events'] if e['index'] == index))
        catalog = {d['announcement_id']:d for d in self.inputs[paths['documents']]}
        return progress, candidate, review, catalog

    def test_all_events_and_associations_preserved_in_original_order(self):
        events, linked, queue, summary = self.result
        self.assertEqual([e['index'] for e in events], list(range(216)))
        self.assertEqual([e['index'] for e in queue], list(range(216)))
        original = self.inputs[self.spec['paths']['coverage']]
        self.assertEqual(len(linked), 2038)
        for i, (old, new) in enumerate(zip(original, linked)):
            self.assertEqual(old, {k:new[k] for k in old})
            self.assertEqual(new['coverage_row'], i)
        self.assertEqual(sum(r['source_event_index'] is not None for r in linked), 770)
        self.assertEqual(summary['source_associations_by_model']['asr'], 630)
        self.assertEqual(summary['full_observed_events'], 662)

    def test_missing_ratios_match_frozen_population(self):
        summary = self.result[3]
        self.assertEqual(summary['verified_ratio_fields'], 367)
        self.assertEqual(summary['missing_ratios'], dict(gross_cash_per_share=4, bonus_per_share=154, transfer_per_share=123))
        self.assertEqual(summary['review_states'], dict(PARTIAL_SOURCE_FIELDS=171, ISSUER_TERMS_COMPLETE=45))

    def test_candidates_never_promoted_and_unknown_never_zero(self):
        args = list(self.event_inputs(0))
        args[1]['fields']['bonus_per_share'].update(value='0', status='SOURCE_VERIFIED_ISSUER_TERMS_ONLY')
        e = event_gaps(*args)
        self.assertIsNone(e['source_verified_ratios']['bonus_per_share'])
        self.assertIn('RATIO_UNKNOWN:bonus_per_share', e['public_evidence_gap_codes'])

    def test_explicit_zero_retained_and_dates_not_applicable(self):
        e = self.result[0][195]
        self.assertEqual(e['source_verified_ratios']['bonus_per_share'], '0')
        for k in CLOCKS[1:]:
            self.assertEqual(e['dates'][k], dict(value=None, status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'))

    def test_unknown_share_ratio_cannot_justify_not_applicable_date(self):
        args = list(self.event_inputs(0))
        args[2]['fields'][CLOCKS[1]].update(status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES')
        with self.assertRaisesRegex(ValueError, 'Unsupported not-applicable'):
            event_gaps(*args)

    def test_legacy_fields_remain_not_recorded(self):
        summary = self.result[3]
        self.assertEqual(summary['legacy_review_indices'], [69,113,114,134,188,207,212])
        e = self.result[0][69]
        self.assertEqual(e['source_verified_ratios']['gross_cash_per_share'], '0.1264')
        self.assertIsNone(e['tax']['initial_withholding_rate'])
        self.assertTrue(all(e['dates'][k]['status'] == 'NOT_RECORDED_LEGACY_REVIEW' for k in CLOCKS))
        self.assertIsNone(e['all_associated_documents_reviewed_declared'])

    def test_missing_document_declaration_is_unknown(self):
        self.assertEqual(self.result[3]['all_document_review_attestations'], dict(true=137, false=1, not_recorded=78))
        self.assertIsNone(self.result[0][0]['all_associated_documents_reviewed_declared'])

    def test_unreadable_document_never_certified(self):
        e = self.result[0][80]
        self.assertEqual(e['unavailable_source_ids'], ['1200008448'])
        self.assertFalse(e['all_associated_documents_reviewed_declared'])
        self.assertIn('ASSOCIATED_SOURCE_UNAVAILABLE', e['public_evidence_gap_codes'])
        args = list(self.event_inputs(80)); args[2]['all_associated_documents_reviewed'] = True
        with self.assertRaisesRegex(ValueError, 'attestation contradicts'):
            event_gaps(*args)

    def test_recorded_pages_do_not_prove_full_independent_review(self):
        e = self.result[0][212]
        self.assertEqual(e['documents'][0]['recorded_pages'], [1,3])
        self.assertTrue(e['recorded_pages_are_not_independent_full_read_certification'])
        self.assertIn('ALL_DOCUMENT_REVIEW_ATTESTATION_NOT_RECORDED', e['public_evidence_gap_codes'])

    def test_conflicts_keep_unresolved_or_missing_resolution_flags(self):
        for index in (17,32,44,80,144,166,181,190,197):
            e = self.result[0][index]
            self.assertTrue(e['unresolved_source_conflicts'])
            self.assertIn('RECORDED_SOURCE_CONFLICT_UNRESOLVED', e['public_evidence_gap_codes'])
        self.assertTrue(self.result[0][134]['unresolved_gross_amount_conflict'])
        # A recorded issuer-complete flag does not silently resolve the capital conflict.
        self.assertTrue(self.result[0][197]['issuer_terms_complete_declared'])
        self.assertFalse(self.result[0][197]['full_strategy_replay_qualified'])

    def test_mixed_transfer_tax_not_inferred_from_initial_net_cash(self):
        for index in (198,199,205,213,214,215):
            e = self.result[0][index]
            self.assertIsNone(e['tax']['final_rates'])
            self.assertIn('POSITIVE_TRANSFER_TAX_STATUS_UNKNOWN', e['public_evidence_gap_codes'])

    def test_declared_account_flags_not_string_truthiness(self):
        self.assertIs(flag('False'), False)
        self.assertIs(flag('True'), True)
        self.assertIsNone(flag(None))
        for value in ('', 'false', 0, 1):
            with self.assertRaises(ValueError):
                flag(value)

    def test_candidates_or_invalid_numbers_cannot_be_source_values(self):
        args = list(self.event_inputs(195)); args[2]['fields'][RATIOS[0]]['status'] = 'UNIQUE_UNREVIEWED'
        with self.assertRaisesRegex(ValueError, 'not a reviewed source'):
            event_gaps(*args)
        for value in ('NaN', 'Infinity', '-0.01', 0):
            with self.assertRaises(ValueError):
                number(value)

    def test_dropped_or_duplicated_coverage_rejected(self):
        for mutation in ('drop', 'duplicate'):
            inputs = deepcopy(self.inputs); rows = inputs[self.spec['paths']['coverage']]
            if mutation == 'drop': rows.pop()
            else: rows[-1] = deepcopy(rows[0])
            with self.assertRaises(ValueError):
                build(self.spec, inputs)

    def test_missing_case_and_wrong_model_rejected(self):
        for mutation in ('drop', 'model', 'unknown_event'):
            inputs = deepcopy(self.inputs); rows = inputs[self.spec['paths']['cases']]
            if mutation == 'drop': rows.pop()
            elif mutation == 'model': rows[0]['model'] = 'invented'
            else: rows[0]['event_index'] = 999
            with self.assertRaises(ValueError):
                build(self.spec, inputs)

    def test_input_hash_change_rejected_before_inventory(self):
        original = Path.read_bytes
        target = ROOT/self.spec['paths']['progress']
        def changed(path):
            data = original(path)
            return data+b'\n' if path == target else data
        with patch.object(Path, 'read_bytes', changed):
            with self.assertRaisesRegex(ValueError, 'Frozen input changed'):
                load_inputs()

    def test_inventory_works_offline_and_cannot_publish_performance(self):
        with patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden')):
            result = build(self.spec, self.inputs)
        summary = result[3]
        for key in ('qualified_win_rate', 'real_settlement_error_cny'):
            self.assertIsNone(summary[key])
        for key in ('model_retrained', 'new_market_backtest', 'new_pnl_computed', 'live_trading_approved', 'all_event_terms_complete'):
            self.assertIs(summary[key], False)
        for key in ('new_settlement_passes', 'network_requests', 'original_overdue_batches_closed', 'new_source_fields_verified'):
            self.assertEqual(summary[key], 0)
        self.assertEqual(summary['status'], 'PAPER_ONLY_BLOCKED')


if __name__ == '__main__':
    unittest.main()
