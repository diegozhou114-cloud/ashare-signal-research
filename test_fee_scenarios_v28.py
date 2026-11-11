"""Financial and evidence boundaries for the new, explicitly conditional scope."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest

import pandas as pd

from asr_reference_ingest import ROOT
from asr_fee_scenarios_v28 import disclosed_fees, eligible_fee_case, research_cash_event, replay
from asr_validation_v11 import genuine_settlement_gate


class FeeScenarioTests(unittest.TestCase):
    def setUp(self):
        self.spec = json.loads((ROOT / 'research/asr_v28_disclosed_fees.json').read_text())
        self.cases = json.loads((ROOT / 'reports_v3/asr_v23/cases.json').read_text())
        self.case = deepcopy(self.cases[0])
        self.review = json.loads((ROOT / 'research/asr_v23_reviewed_blockers.json').read_text())
        self.calendar = pd.bdate_range('2013-05-20', '2013-05-30')
        self.bars = pd.DataFrame(dict(date=self.calendar, raw_open=24.55, raw_close=24.55,
            source_row_valid=True, is_suspended=False, is_st=False))
        self.bars.loc[self.bars.date.eq('2013-05-27'), ['raw_open', 'raw_close']] = 28.0
        self.catalog = pd.DataFrame([dict(symbol='sh600389', record_date='2013-05-23', ex_date='2013-05-24')])

    def altered_event(self, **fields):
        self.case['frozen_event'].update(fields)
        next(e for e in self.review['events'] if e['symbol'] == 'sh600389')['legacy_event'].update(fields)

    def result(self, multiplier='1'):
        return replay(self.case, self.bars, self.calendar, self.catalog, self.review, self.spec, multiplier)

    def test_all_fee_only_targets_selected_without_outcomes(self):
        self.assertEqual([c['case_id'] for c in self.cases if eligible_fee_case(c, self.spec)], self.spec['fee_only_case_ids'])
        case = deepcopy(self.case)
        case['economic_pnl_cny'] = '-999999999'
        self.assertTrue(eligible_fee_case(case, self.spec))
        case['blockers'].append('UNKNOWN_TAX')
        self.assertFalse(eligible_fee_case(case, self.spec))
        case['blockers'] = []
        self.assertFalse(eligible_fee_case(case, self.spec))

    def test_derived_supplement_does_not_become_announced(self):
        event = research_cash_event(self.case, self.review)
        self.assertIsNone(event['announced_short_supplement_per_old_share'])
        self.assertEqual(event, self.case['frozen_event'])

    def test_changed_source_identity_rejected(self):
        self.case['frozen_event']['cash_per_share'] = '1'
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            research_cash_event(self.case, self.review)

    def test_unverified_primary_rejected(self):
        self.altered_event(primary_verified=False)
        with self.assertRaisesRegex(ValueError, 'primary verification'):
            research_cash_event(self.case, self.review)

    def test_changed_primary_fingerprint_rejected(self):
        self.altered_event(primary_sha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'primary source'):
            research_cash_event(self.case, self.review)

    def test_unknown_share_ratio_rejected(self):
        self.altered_event(bonus_per_share=None)
        with self.assertRaises(ValueError):
            research_cash_event(self.case, self.review)

    def test_share_distribution_rejected(self):
        self.altered_event(transfer_per_share='0.1')
        with self.assertRaisesRegex(ValueError, 'pure cash'):
            research_cash_event(self.case, self.review)

    def test_future_or_reversed_announcement_rejected(self):
        self.altered_event(announcement_date='2013-05-24')
        with self.assertRaisesRegex(ValueError, 'clocks'):
            research_cash_event(self.case, self.review)

    def test_tax_conflict_not_relaxed(self):
        self.altered_event(tax_conflict=True)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            research_cash_event(self.case, self.review)

    def test_published_net_conflict_not_relaxed(self):
        next(e for e in self.review['events'] if e['symbol'] == 'sh600389')['published_terms']['upfront_net'] = '0.15'
        with self.assertRaisesRegex(ValueError, 'net/rate conflict'):
            research_cash_event(self.case, self.review)

    def test_tax_rate_change_rejected(self):
        self.review['legacy_rates']['short_total'] = '.10'
        with self.assertRaisesRegex(ValueError, 'tax regime'):
            research_cash_event(self.case, self.review)

    def test_frozen_diagnostic_conflict_rejected(self):
        self.case['tax_diagnostics']['per_share']['short_supplement'] = '0.015'
        with self.assertRaisesRegex(ValueError, 'supplement conflict'):
            research_cash_event(self.case, self.review)

    def test_fees_separate_stamp_and_stress_broker_components(self):
        p = self.spec['fee_policy']
        buy = disclosed_fees(400, '24.57455', 'buy', p, '1')
        self.assertEqual(buy, dict(notional='9829.82', commission='5.00', transfer_fee='0.10', stamp_tax='0.00', total='5.10'))
        sell = disclosed_fees(400, '27.972', 'sell', p, '4')
        self.assertEqual(sell['stamp_tax'], '11.19')
        self.assertEqual(sell['commission'], '20.00')
        self.assertEqual(sell['transfer_fee'], '0.45')

    def test_nonfinite_negative_fractional_and_unregistered_fees_rejected(self):
        for q, p, side, m in [(0, '1', 'buy', '1'), (100.5, '1', 'buy', '1'), (100, 'NaN', 'buy', '1'),
                              (100, '-1', 'buy', '1'), (100, '1', 'other', '1'), (100, '1', 'buy', '3')]:
            with self.subTest(q=q, p=p, side=side, m=m), self.assertRaises(ValueError):
                disclosed_fees(q, p, side, self.spec['fee_policy'], m)

    def test_paid_after_sale_liability_not_fabricated_debit(self):
        result = self.result()
        self.assertEqual(result['final_snapshot']['physical_shares']['sh600389'], 0)
        self.assertEqual(Decimal(result['final_snapshot']['dividend_tax_reserve']), Decimal('9.60'))
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in result['receipts']))
        payment = next(r for r in result['receipts'] if r['kind'] == 'cash_dividend')
        self.assertEqual((payment['date'], payment['cash_delta']), ('2013-05-30', '60.80'))
        sold = next(s for s in result['snapshots'] if s['date'] == '2013-05-27')
        self.assertEqual(Decimal(sold['dividend_receivable']), Decimal('60.80'))

    def test_stress_changes_only_fees_and_nav(self):
        a, b = self.result('1'), self.result('4')
        self.assertEqual(a['original_orders'], b['original_orders'])
        self.assertEqual(a['source_event'], b['source_event'])
        self.assertEqual(a['tax_disposals'], b['tax_disposals'])
        extra = sum(Decimal(f['total']) for f in b['fees']) - sum(Decimal(f['total']) for f in a['fees'])
        self.assertEqual(Decimal(a['economic_pnl_cny']) - Decimal(b['economic_pnl_cny']), extra)

    def test_additional_unreviewed_entitlement_rejected(self):
        self.catalog.loc[1] = ['sh600389', '2013-05-22', '2013-05-23']
        with self.assertRaisesRegex(ValueError, 'Additional unknown'):
            self.result()

    def test_missing_price_and_suspended_trade_rejected(self):
        self.bars = self.bars[self.bars.date.ne('2013-05-27')]
        with self.assertRaisesRegex(ValueError, 'Missing exact raw order'):
            self.result()
        self.setUp()
        self.bars.loc[self.bars.date.eq('2013-05-27'), 'is_suspended'] = True
        with self.assertRaisesRegex(ValueError, 'trade status'):
            self.result()

    def test_payment_outside_calendar_rejected(self):
        self.calendar = self.calendar[self.calendar < '2013-05-30']
        with self.assertRaisesRegex(ValueError, 'Payment beyond'):
            self.result()

    def test_original_strict_gate_remains_blocked(self):
        self.assertEqual(genuine_settlement_gate()['status'], 'BLOCKED')
        self.assertIsNone(self.result()['qualified_win_rate'])
        self.assertFalse(self.result()['full_strategy_replay_qualified'])


if __name__ == '__main__':
    unittest.main()
