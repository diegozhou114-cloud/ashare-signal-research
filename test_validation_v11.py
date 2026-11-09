"""Offline checks for chronological risk rules and the real decision replay path."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from asr_replay_v8 import feature_rows, top_predictions
from asr_universe_v8 import load_spec
from asr_validation_v11 import (NAMES, assert_decision_invariance, decision_features,
    entry_overlay, genuine_settlement_gate, perturb_future, risk_mask, score_decisions)
from execution_v3 import _prepare
from research_execution import simulate_batches
from test_asr_universe_v8 import fixture


class FixedModel:
    def predict(self, x):
        return x.ret_1.fillna(0).to_numpy()


class ValidationTests(unittest.TestCase):
    def case(self, published='2020-02-03'):
        return dict(symbol='sh600036', delisting_period_start='2020-02-10',
                    delisting_period_published_date=published)

    def features(self, bars, dates, cases=()):
        return decision_features(bars, 'sh600036', dates, load_spec(), list(cases))

    def scores(self, x, columns, dates):
        folds = [(dates[0], dates[-1] + pd.Timedelta(days=1),
                  dict(asr=FixedModel(), ridge=FixedModel()))]
        return score_decisions(x, columns, folds)

    def test_notice_has_no_same_day_or_backward_exclusion(self):
        actual = risk_mask('sh600036', ['2020-02-02', '2020-02-03', '2020-02-04'], [self.case()])
        self.assertEqual(actual.tolist(), [False, False, True])

    def test_future_delisted_code_not_globally_blacklisted(self):
        self.assertFalse(risk_mask('sh600036', ['2019-01-01'], [self.case()]).any())
        self.assertFalse(risk_mask('sh600001', ['2021-01-01'], [self.case()]).any())

    def test_missing_period_is_not_promoted_to_a_verified_notice(self):
        self.assertFalse(risk_mask('sh600036', ['2021-01-01'],
                         [dict(symbol='sh600036', delisting_period_published_date='2020-01-01')]).any())

    def test_overlay_preserves_unknown_pit_and_original_source(self):
        b, dates = fixture()
        original = b.copy(deep=True)
        x = entry_overlay(b, 'sh600036', [self.case(str(dates[300].date()))])
        self.assertTrue(x.pit_eligible.iloc[:301].isna().all())
        self.assertTrue(x.pit_eligible.iloc[301:].eq(False).all())
        pd.testing.assert_frame_equal(b, original)

    def test_overlay_does_not_prevent_existing_holding_exit(self):
        days = pd.bdate_range('2020-01-01', periods=12)
        bars = pd.DataFrame(dict(date=days, open=10., close=10., raw_open=10., raw_close=10.,
                                 amount=1e8, is_st=False, is_suspended=False))
        b = entry_overlay(bars, 'sh600036', [self.case(str(days[2].date()))])
        pred = pd.DataFrame(dict(date=[days[0], days[5]], symbol='sh600036', score=1.))
        _, _, orders, trades = simulate_batches(pred, _prepare({'sh600036': b}, ['sh600036']),
                                                days, 5, mode='diagnostic')
        self.assertEqual(len(trades), 1)
        self.assertTrue(trades.closed.iloc[0])
        self.assertEqual(trades.exit_date.iloc[0], days[6])
        self.assertIn('known_ineligible', orders.reason.dropna().tolist())

    def test_features_and_scores_do_not_contain_evaluation_labels(self):
        b, days = fixture()
        x, columns = self.features(b, days)
        self.assertEqual(len(columns), 66)
        self.assertNotIn('forward_ret', x)
        self.assertNotIn('forward_ret', self.scores(x, columns, days))

    def test_rule_volume_uses_previous_five_and_requires_actual_cross(self):
        b, days = fixture()
        b['close'] = 10.
        b['open'] = 10.
        b.loc[len(b)-2, 'close'] = 9.5
        b.loc[len(b)-1, ['close', 'open', 'volume']] = [10.5, 10.4, 30000000.]
        x, _ = self.features(b, days)
        last = x.iloc[-1]
        self.assertEqual(last.volume_ratio_previous5, 3.)
        self.assertTrue(last.rule_volume)
        b.loc[len(b)-2, 'close'] = 11.
        y, _ = self.features(b, days)
        self.assertFalse(y.rule_volume.iloc[-1])

    def test_rule_rsi_scale_and_strict_thresholds(self):
        b, days = fixture()
        supplied = pd.DataFrame(dict(date=days[-3:], symbol='sh600036',
            ret_1=[.02, .02, .01], rsi14=[.29, .30, .29], ma_5=.01, ma_20=.01,
            forward_ret=[1., -1., np.nan]))
        with patch('asr_validation_v11.feature_rows', return_value=(supplied, ['ret_1'])):
            x, _ = self.features(b, days)
        self.assertEqual(x.rule_reversal.tolist(), [True, False, False])

    def test_full_prefix_replay_passes_both_future_variants(self):
        b, days = fixture()
        cutoff = days[300]
        x, cols = self.features(b, days)
        scores = self.scores(x, cols, days)
        for changed in [b[b.date.le(cutoff)], perturb_future(b, cutoff)]:
            y, _ = self.features(changed, days)
            report = assert_decision_invariance(x, y, scores, self.scores(y, cols, days), cutoff, days)
            self.assertEqual(report['status'], 'PASS')

    def test_future_price_perturbation_is_not_an_alias_for_truncation(self):
        b, days = fixture()
        changed = perturb_future(b, days[300])
        self.assertTrue(changed.candidate_interval.iloc[301:].all())
        self.assertFalse(changed.close.iloc[301:].equals(b.close.iloc[301:]))
        pd.testing.assert_series_equal(changed.close.iloc[:301], b.close.iloc[:301])

    def test_actual_replay_detects_injected_lookahead(self):
        b, days = fixture()
        cutoff = days[300]
        def leaky(bars, symbol, sessions, spec):
            x, columns = feature_rows(bars, symbol, sessions, spec)
            future = bars.set_index('date').close.shift(-1)
            x['ret_1'] = x.date.map(future).astype('float32')
            return x, columns
        with patch('asr_validation_v11.feature_rows', side_effect=leaky):
            x, cols = self.features(b, days)
            y, _ = self.features(perturb_future(b, cutoff), days)
        with self.assertRaises(AssertionError):
            assert_decision_invariance(x, y, self.scores(x, cols, days),
                                       self.scores(y, cols, days), cutoff, days)

    def test_future_announcement_does_not_change_past_membership(self):
        b, days = fixture()
        cutoff = days[300]
        x, cols = self.features(b, days)
        y, _ = self.features(b, days, [self.case(str(days[301].date()))])
        assert_decision_invariance(x, y, self.scores(x, cols, days),
                                   self.scores(y, cols, days), cutoff, days)

    def test_changed_membership_and_empty_audit_cannot_pass(self):
        b, days = fixture()
        x, cols = self.features(b, days)
        s = self.scores(x, cols, days)
        with self.assertRaises(AssertionError):
            assert_decision_invariance(x, x.iloc[1:], s, s, days[-1], days)
        with self.assertRaises(ValueError):
            assert_decision_invariance(x.iloc[:0], x.iloc[:0], s, s, days[-1], days)

    def test_sparse_selection_does_not_add_filler_or_change_calendar(self):
        _, days = fixture()
        p = pd.DataFrame(dict(date=[days[5], days[5], days[10]], symbol=['sh600036','sh600001','sh600036'],
                              tsp_reversal_adapted=[1., 1., np.nan]))
        selected = top_predictions(p, 'tsp_reversal_adapted', days)
        self.assertEqual(selected.symbol.tolist(), ['sh600001', 'sh600036'])
        self.assertTrue(selected.date.eq(days[5]).all())

    def test_incomplete_real_settlement_stays_blocked(self):
        gate = genuine_settlement_gate()
        self.assertEqual(gate['status'], 'BLOCKED')
        self.assertEqual(len(gate['missing']), 5)
        self.assertIsNone(gate['qualified_win_rate'])

    def test_float32_tolerance_cannot_hide_a_changed_top20_order(self):
        b, days = fixture()
        x, cols = self.features(b, days)
        a = self.scores(x, cols, days)
        # Duplicate a second security with equal scores, then reverse the tie
        # using a numerically tiny Ridge change. Membership/order must still fail.
        x = pd.concat([x, x.assign(symbol='sh600001')], ignore_index=True)
        a = pd.concat([a, a.assign(symbol='sh600001')], ignore_index=True)
        changed = a.copy()
        changed.loc[changed.symbol.eq('sh600036'), 'ridge'] += 1e-8
        with self.assertRaises(AssertionError):
            assert_decision_invariance(x, x, a, changed, days[-1], days)


if __name__ == '__main__':
    unittest.main()
