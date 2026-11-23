"""Adversarial cases for source closure and exact opening-time evidence."""
import copy
import json
from pathlib import Path
import unittest

from asr_evidence_merge_v67 import (OPEN_UNVERIFIED, SUPPLEMENT, closed_source_gate,
                                  merge_records, opening_suspension_proven)


def claim(text='公司股票自2025年4月28日开市起停牌。', precision='OPEN',
          end='2025-04-30', kind='RESUMPTION_EXCLUSIVE'):
    return dict(claim_id='supp-1', start_date='2025-04-28', end_date=end, end_kind=kind,
                start_precision=precision, start_evidence=[dict(quote=text)],
                reviewed_as_affirmative_issuer_state=True, original_signal_pit_available=False,
                actual_resumption_execution_verified=False)


def records(c=None, target='2025-04-28', leg='entry'):
    inventory = [dict(symbol='sh600001', exact_date=target, reviewed_primary_state='UNKNOWN_EXACT_DATE_REASON',
                      review_progress='REVIEWED_NO_EXACT_DATE_PROOF', fills_created='False',
                      usable_for_original_signal='False', original_payload='retain me')]
    legs = [dict(symbol='sh600001', exact_benchmark_date=target, leg=leg,
                 leg_status='EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE',
                 reviewed_primary_state='UNKNOWN_EXACT_DATE_REASON', required_execution_constraint='SOURCE_UNRESOLVED',
                 fills_created='False', selection_changed='False', selected_by='asr|ridge')]
    reviewed = [dict(symbol='sh600001', exact_date=target, claims=[c or claim()], review_note='Exact state evidence only.')]
    providers = {('sh600001', target): dict(provider_status='PROVIDER_REPORTED_NO_TRADE')}
    return inventory, legs, reviewed, providers


def closed_inputs():
    tasks = [dict(symbol=f'sh{i:06d}', exact_date='2025-04-28') for i in range(316)]
    spec = dict(tasks=tasks)
    review = dict(reviewed_dates=copy.deepcopy(tasks), visual_reviews=[{}, {}])
    receipt = dict(status='PASS', reviewed_dates=316, exact_date_rows_preserved=327,
                   original_legs_preserved=860, independently_rerendered_pages=2,
                   independently_reextracted_pages=2, new_fills=0, new_account_replays=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    extra_spec = dict(tasks=copy.deepcopy(tasks[:47]))
    extra_review = dict(reviewed_dates=copy.deepcopy(tasks[:47]), visual_reviews=[{}])
    extra_receipt = dict(status='PASS_SEPARATE_SUPPLEMENTAL_EVIDENCE_NOT_MERGED', reviewed_dates=47,
                         remaining_review_dates=0, acquired_source_documents_preserved=243,
                         frozen_v64_state_changes=0, new_fills=0, new_account_replays=0,
                         independently_rerendered_pages=1, independently_reextracted_pages=1,
                         qualified_win_rate=None, whole_history_net_metrics=None)
    return spec, review, receipt, extra_spec, extra_review, extra_receipt


class EvidenceMergeTests(unittest.TestCase):
    def test_opening_suspension_rejects_entry_without_creating_fill(self):
        inputs = records()
        old = copy.deepcopy(inputs)
        dates, legs = merge_records(*inputs)
        self.assertEqual(inputs, old)
        self.assertEqual(dates[0]['merged_primary_state'], SUPPLEMENT)
        self.assertEqual(legs[0]['merged_required_execution_constraint'], 'REJECT_ENTRY_NO_FILL')
        self.assertEqual(legs[0]['fills_created'], 'False')
        self.assertEqual(legs[0]['selection_changed'], 'False')
        self.assertEqual({k: legs[0][k] for k in old[1][0]}, old[1][0])

    def test_exit_requires_later_execution_evidence(self):
        _, legs = merge_records(*records(leg='exit'))
        self.assertEqual(legs[0]['merged_required_execution_constraint'],
                         'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION')

    def test_date_without_time_does_not_prove_opening_suspension(self):
        c = claim('公司股票于2025年4月28日停牌。', 'DATE_ONLY')
        dates, legs = merge_records(*records(c))
        self.assertEqual(dates[0]['merged_primary_state'], SUPPLEMENT)
        self.assertEqual(legs[0]['merged_required_execution_constraint'], OPEN_UNVERIFIED)
        self.assertEqual(legs[0]['required_execution_constraint'], 'SOURCE_UNRESOLVED')

    def test_explicit_single_day_inclusive_confirmation_proves_that_day(self):
        c = claim('公司股票于2025年4月28日停牌1天。', 'DATE_ONLY', '2025-04-28', 'CONFIRMED_THROUGH_INCLUSIVE')
        self.assertTrue(opening_suspension_proven(c, '2025-04-28'))

    def test_afternoon_start_does_not_reject_that_morning_open(self):
        c = claim('公司股票于2025年4月28日下午13时起停牌一天。', 'DATE_ONLY')
        self.assertFalse(opening_suspension_proven(c, '2025-04-28'))
        self.assertTrue(opening_suspension_proven(c, '2025-04-29'))

    def test_resumption_date_is_exclusive(self):
        with self.assertRaisesRegex(ValueError, 'outside'):
            opening_suspension_proven(claim(), '2025-04-30')

    def test_unknown_date_is_not_dropped_or_upgraded(self):
        inputs = records()
        inputs[2][0]['claims'] = []
        dates, legs = merge_records(*inputs)
        self.assertEqual(len(dates), 1)
        self.assertEqual(len(legs), 1)
        self.assertEqual(dates[0]['merged_primary_state'], 'UNKNOWN_EXACT_DATE_REASON')
        self.assertEqual(legs[0]['merged_required_execution_constraint'], 'SOURCE_UNRESOLVED')

    def test_prior_confirmed_state_cannot_be_overwritten(self):
        inputs = records()
        inputs[0][0]['reviewed_primary_state'] = 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'
        with self.assertRaisesRegex(ValueError, 'cannot replace'):
            merge_records(*inputs)

    def test_positive_quote_conflict_requires_adjudication(self):
        inputs = records()
        inputs[3]['sh600001', '2025-04-28']['provider_status'] = 'QUOTE_PRESENT'
        with self.assertRaisesRegex(ValueError, 'provider'):
            merge_records(*inputs)
        inputs = records()
        inputs[1][0]['leg_status'] = 'QUOTE_PRESENT_EXECUTION_UNVERIFIED'
        with self.assertRaisesRegex(ValueError, 'existing quote'):
            merge_records(*inputs)

    def test_pit_or_execution_promotion_is_rejected(self):
        for flag in ('original_signal_pit_available', 'actual_resumption_execution_verified'):
            inputs = records()
            inputs[2][0]['claims'][0][flag] = True
            with self.assertRaisesRegex(ValueError, 'PIT or execution'):
                merge_records(*inputs)

    def test_duplicate_dates_are_rejected(self):
        inputs = records()
        inputs[0].append(copy.deepcopy(inputs[0][0]))
        with self.assertRaisesRegex(ValueError, 'Duplicate exact date'):
            merge_records(*inputs)

    def test_complete_source_gate_accepts_both_completed_scopes(self):
        closed_source_gate(*closed_inputs())

    def test_partial_green_primary_audit_cannot_authorize_merge(self):
        inputs = closed_inputs()
        inputs[1]['reviewed_dates'] = inputs[1]['reviewed_dates'][:300]
        inputs[2]['reviewed_dates'] = 300
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            closed_source_gate(*inputs)

    def test_reordered_or_partial_supplement_cannot_authorize_merge(self):
        for change in ('reverse', 'partial'):
            inputs = closed_inputs()
            rows = inputs[4]['reviewed_dates']
            inputs[4]['reviewed_dates'] = rows[::-1] if change == 'reverse' else rows[:-1]
            with self.assertRaisesRegex(ValueError, 'incomplete or reordered'):
                closed_source_gate(*inputs)

    def test_completed_dates_with_partial_page_audit_cannot_authorize_merge(self):
        inputs = closed_inputs()
        inputs[5]['independently_rerendered_pages'] = 0
        with self.assertRaisesRegex(ValueError, 'page audit scope'):
            closed_source_gate(*inputs)

    def test_actual_40_audited_claims_keep_two_date_only_open_exceptions(self):
        review = json.loads((Path(__file__).resolve().parent/'research/asr_v66_review_batch05.json').read_text())
        claims = [(row,c) for row in review['reviewed_dates'] for c in row['claims']]
        self.assertEqual(len(claims), 40)
        unproven = {(row['symbol'],row['exact_date']) for row,c in claims
                    if not opening_suspension_proven(c,row['exact_date'])}
        self.assertEqual(unproven, {('sh600309','2018-09-27'),('sz002280','2020-06-24')})


if __name__ == '__main__':
    unittest.main()
