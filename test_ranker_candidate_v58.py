"""Synthetic chronology/grouping tests; no real training or market outcomes."""
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_ranker_candidate_v58 as c
from model_pipeline_v3 import prepare


class RankerInputTests(unittest.TestCase):
    def setUp(self):
        dates = pd.bdate_range('2023-01-02', periods=330)
        self.bars = {}
        for k, symbol in enumerate(['sh000300', 'sh600000', 'sz000001', 'sh600004']):
            level = 10*np.exp(.0003*np.arange(330)+.02*np.sin(np.arange(330)/(5+k)))
            self.bars[symbol] = pd.DataFrame(dict(date=dates, open=level*.999, close=level,
                high=level*1.02, low=level*.98, volume=1000000., amount=1.e8))
        # Some outcomes of a stock that fails liquidity must still enter original target ranks.
        self.bars['sh600004']['amount'] = 100.
        self.universe = pd.DataFrame(dict(symbol=['sh600000', 'sz000001', 'sh600004']))
        self.cfg = dict(horizon=5, min_daily_turnover_cny=30000000)
        self.window = dict(train_start=str(dates[270].date()), train_end=str(dates[300].date()),
                           label_cutoff=str(dates[306].date()))

    def panel(self, bars=None):
        bars = self.bars if bars is None else bars
        return c.training_panel(self.universe, ((s, bars[s]) for s in self.universe.symbol),
                                bars['sh000300'], self.cfg, self.window)

    def test_streamed_inputs_match_original_all_stock_prepare(self):
        original, features, _ = prepare(self.universe, self.bars, self.cfg)
        original = original.loc[original.date.between(self.window['train_start'], self.window['train_end']) &
                                original.liq_ok & original.target.notna()].reset_index(drop=True)
        streamed, columns = self.panel()
        self.assertEqual(columns, features)
        pd.testing.assert_frame_equal(streamed, original)

    def test_future_prices_volume_and_amount_do_not_change_training(self):
        original, _ = self.panel()
        altered = {s: b.copy() for s, b in self.bars.items()}
        for bars in altered.values():
            mask = bars.date.gt(self.window['label_cutoff'])
            bars.loc[mask, ['open', 'close', 'high', 'low', 'volume', 'amount']] *= 71
        changed, _ = self.panel(altered)
        pd.testing.assert_frame_equal(original, changed)

    def test_label_is_exact_next_open_to_sixth_open(self):
        panel, _ = self.panel()
        row = panel.iloc[0]
        bars = self.bars[row.symbol].set_index('date')
        dates = self.bars['sh000300'].date.tolist()
        pos = dates.index(row.date)
        self.assertEqual(row.entry_date, dates[pos+1])
        self.assertEqual(row.label_end, dates[pos+6])
        self.assertAlmostEqual(row.forward_ret, bars.loc[dates[pos+6], 'open']/bars.loc[dates[pos+1], 'open']-1)

    def test_full_history_age_and_rolling_context_retained(self):
        panel, features = self.panel()
        self.assertEqual(int(panel.age.min()), 270)
        self.assertTrue(panel[['ret_120', 'ma_120', 'vol_120']].iloc[0].notna().all())

    def test_training_dates_stop_before_label_cutoff(self):
        panel, _ = self.panel()
        self.assertTrue(panel.date.le(self.window['train_end']).all())
        self.assertTrue(panel.label_end.le(self.window['label_cutoff']).all())
        self.assertEqual(str(panel.label_end.max().date()), self.window['label_cutoff'])

    def test_ineligible_stock_retained_for_original_cross_section_target(self):
        panel, _ = self.panel()
        self.assertNotIn('sh600004', panel.symbol.tolist())
        eligible_only = panel.groupby('date').excess.rank(pct=True)-.5
        self.assertTrue((panel.target != eligible_only).any())


class RankerGroupTests(unittest.TestCase):
    def fixture(self):
        return pd.DataFrame(dict(date=['2025-01-02']*5+['2025-01-03']*3,
            symbol=['e', 'd', 'c', 'b', 'a', 'g', 'f', 'h'],
            excess=[-.05, -.04, -.03, -.02, -.01, 10., 10., 10.], f0=np.arange(8)))

    def test_hand_calculated_five_grades_and_constant_day(self):
        p, matrix, labels, groups = c.ranking_arrays(self.fixture(), ['f0'])
        np.testing.assert_array_equal(groups, [5, 3])
        np.testing.assert_array_equal(labels, [4, 3, 2, 1, 0, 3, 3, 3])
        self.assertEqual(matrix.f0.dtype, np.dtype('float32'))
        self.assertEqual(int(groups.sum()), len(p))

    def test_groups_are_contiguous_dates_and_permutation_invariant(self):
        a = c.ranking_arrays(self.fixture(), ['f0'])
        b = c.ranking_arrays(self.fixture().sample(frac=1, random_state=9), ['f0'])
        pd.testing.assert_frame_equal(a[0], b[0])
        for left, right in zip(a[2:], b[2:]):
            np.testing.assert_array_equal(left, right)
        for part in np.split(a[0].date.to_numpy(), np.cumsum(a[3])[:-1]):
            self.assertEqual(len(set(part)), 1)

    def test_other_query_outcomes_do_not_change_first_query_labels(self):
        p = self.fixture()
        before = c.ranking_arrays(p, ['f0'])[2][:5]
        p.loc[p.date.eq('2025-01-03'), 'excess'] = [-100, 100, 0]
        np.testing.assert_array_equal(before, c.ranking_arrays(p, ['f0'])[2][:5])

    def test_ties_do_not_depend_on_security_code(self):
        p = self.fixture().iloc[:5].copy()
        p['excess'] = [0, 0, 0, 1, 1]
        _, _, labels, _ = c.ranking_arrays(p, ['f0'])
        np.testing.assert_array_equal(labels, [4, 4, 1, 1, 1])

    def test_outcome_metadata_never_enters_feature_matrix(self):
        p = self.fixture().assign(forward_ret=123., label_end='2099-01-01', target=99., secret_future=456.)
        matrix = c.ranking_arrays(p, ['f0'])[1]
        self.assertEqual(matrix.columns.tolist(), ['f0'])

    def test_missing_features_are_native_nan_but_infinity_rejected(self):
        p = self.fixture(); p.loc[0, 'f0'] = np.nan
        self.assertEqual(int(c.ranking_arrays(p, ['f0'])[1].isna().sum().sum()), 1)
        p.loc[0, 'f0'] = np.inf
        with self.assertRaisesRegex(ValueError, 'Infinite'):
            c.ranking_arrays(p, ['f0'])

    def test_duplicate_identity_rejected(self):
        p = self.fixture()
        with self.assertRaisesRegex(ValueError, 'identities'):
            c.ranking_arrays(pd.concat([p, p.iloc[[0]]]), ['f0'])

    def test_missing_outcome_rejected_instead_of_dropping(self):
        p = self.fixture(); p.loc[0, 'excess'] = np.nan
        with self.assertRaisesRegex(ValueError, 'outcomes'):
            c.ranking_arrays(p, ['f0'])


class RankerFreezeTests(unittest.TestCase):
    def test_score_rejects_prior_day_before_reading_candidate(self):
        spec = dict(diagnostic_source=dict(signal_date='2001-01-01'))
        with patch.object(c, 'load_spec', return_value=(spec, 'synthetic')):
            with self.assertRaises(ValueError):
                c.score()

    def test_existing_training_directory_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as name, patch.object(c, 'ROOT', Path(name)), \
             patch.object(c, 'load_spec', return_value=({}, 'synthetic')):
            (Path(name)/c.PUB/'training').mkdir(parents=True)
            with self.assertRaises(FileExistsError):
                c.train()

    def test_uncommitted_rules_rejected(self):
        with tempfile.TemporaryDirectory() as name, patch.object(c, 'ROOT', Path(name)):
            root = Path(name)
            subprocess.run(['git', 'init', '-q', name], check=True)
            subprocess.run(['git', '-C', name, 'config', 'user.email', 'test@example.invalid'], check=True)
            subprocess.run(['git', '-C', name, 'config', 'user.name', 'Synthetic'], check=True)
            path = root/'rules.json'; path.write_text('{}')
            subprocess.run(['git', '-C', name, 'add', 'rules.json'], check=True)
            subprocess.run(['git', '-C', name, 'commit', '-qm', 'synthetic'], check=True)
            c.committed('rules.json')
            path.write_text('{"changed":true}')
            with self.assertRaisesRegex(ValueError, 'Uncommitted'):
                c.committed('rules.json')


if __name__ == '__main__':
    unittest.main()
