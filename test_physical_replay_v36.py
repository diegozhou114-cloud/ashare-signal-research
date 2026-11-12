"""Carry old ledger cases forward and test primary-date certainty separately."""
import json
from unittest.mock import patch
import unittest

import pandas as pd

import physical_replay_v36 as current
import test_physical_replay_v35 as baseline
from asr_reference_ingest import ROOT
from run_asr_physical_v36 import overlay_dates


class CurrentLedgerCases(baseline.PhysicalReplayTests):
    def setUp(self):
        names = ['PhysicalReplay', 'SimulationLedger', 'buy_quantity', 'opening_guard', 'order_fees', 'rank_signals']
        self.patches = [patch.object(baseline, name, getattr(current, name)) for name in names]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()


class PrimaryDateCases(unittest.TestCase):
    def test_confirmed_record_date_does_not_create_entitlement_for_earlier_sold_position(self):
        days, bars, scores, _ = baseline.fixture()
        row = dict(symbol=baseline.SYMBOL, record_date=str(days[8].date()), ex_date=str(days[9].date()))
        ambiguous = current.PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {baseline.SYMBOL: bars}, pd.DataFrame([row]), []).run()
        certain = current.PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {baseline.SYMBOL: bars},
            pd.DataFrame([dict(row, record_date_primary_verified=True)]), []).run()
        self.assertIsNotNone(ambiguous[0]['first_interruption'])
        self.assertIsNone(certain[0]['first_interruption'])
        self.assertEqual(certain[0]['known_calendar_rows'], len(days))
        pd.testing.assert_frame_equal(ambiguous[2], certain[2])

    def test_confirmed_date_with_held_shares_still_rejects_unknown_amount(self):
        days, bars, scores, _ = baseline.fixture()
        catalog = pd.DataFrame([dict(symbol=baseline.SYMBOL, record_date=str(days[3].date()),
            ex_date=str(days[4].date()), record_date_primary_verified=True)])
        result = current.PhysicalReplay(days, scores, 'asr', 5, {baseline.SYMBOL: bars}, catalog, []).run()
        self.assertEqual(result[0]['first_interruption']['reason'], 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')
        self.assertEqual(result[0]['first_interruption']['date'], str(days[3].date()))
        self.assertTrue(result[1].iloc[3:].nav_cny.isna().all())

    def test_primary_date_cannot_filter_earlier_buys(self):
        days, bars, scores, _ = baseline.fixture()
        catalog = pd.DataFrame([dict(symbol=baseline.SYMBOL, record_date=str(days[8].date()), ex_date=str(days[9].date()))])
        a = current.PhysicalReplay(days, scores, 'asr', 5, {baseline.SYMBOL: bars}, catalog, []).run()
        b = current.PhysicalReplay(days, scores, 'asr', 5, {baseline.SYMBOL: bars}, catalog.assign(record_date_primary_verified=True), []).run()
        cutoff = str(days[7].date())
        pd.testing.assert_frame_equal(a[2].query('date <= @cutoff'), b[2].query('date <= @cutoff'))

    def test_legacy_primary_date_flag_remains_supported(self):
        days, bars, scores, _ = baseline.fixture()
        r = dict(symbol=baseline.SYMBOL, record_date=str(days[3].date()), ex_date=str(days[4].date()))
        a = current.PhysicalReplay(days, scores, 'asr', 5, {baseline.SYMBOL: bars}, pd.DataFrame([dict(r, record_date_primary_verified=True)]), []).run()
        b = current.PhysicalReplay(days, scores, 'asr', 5, {baseline.SYMBOL: bars}, pd.DataFrame([dict(r, record_date_primary_verified_v12=True)]), []).run()
        self.assertEqual(a[0], b[0])

    def test_source_unknown_ratios_and_other_period_zero_are_preserved(self):
        review = json.loads((ROOT/'reports_v3/asr_v36/source_review.json').read_text())
        for e in review['events']:
            self.assertIsNone(e['fields']['bonus_per_share']['value'])
            self.assertFalse(e['cash_adapter_ready'])
            if e['symbol'] == 'sz002137':
                self.assertEqual(e['fields']['transfer_per_share']['value'], '0.35')
                self.assertTrue(e['excluded_roles'])
            else:
                self.assertIsNone(e['fields']['transfer_per_share']['value'])

    def test_overlay_updates_only_three_rows_without_claiming_old_primary_provenance(self):
        source = pd.read_csv(ROOT/'reports_v3/asr_v35/event_readiness.csv')
        review = json.loads((ROOT/'reports_v3/asr_v36/source_review.json').read_text())
        new = overlay_dates(source, review)
        self.assertEqual(len(new), 30414)
        self.assertEqual(new.record_date_primary_verified.sum(), 3)
        pd.testing.assert_series_equal(source.record_date_primary_verified_v12, new.record_date_primary_verified_v12)
        self.assertEqual(source.cash_adapter_ready.sum(), new.cash_adapter_ready.sum())

    def test_overlay_rejects_publication_after_record(self):
        source = pd.read_csv(ROOT/'reports_v3/asr_v35/event_readiness.csv')
        review = json.loads((ROOT/'reports_v3/asr_v36/source_review.json').read_text())
        review['events'][0]['announcement_date'] = '2099-01-01'
        with self.assertRaises(AssertionError):
            overlay_dates(source, review)


if __name__ == '__main__':
    unittest.main(verbosity=2)
