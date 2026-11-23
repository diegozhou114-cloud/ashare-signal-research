"""Synthetic calendars/quotes only: no live data or historical model labels."""
from copy import deepcopy
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_four_model_statistics_v90 as stats


def settings():
    return dict(anchor='2026-11-18', cohort_spacing_benchmark_sessions=5, top_k=20,
        horizons=[1, 3, 5], minimum_observation_sessions=120, sensitivity_lags_cohorts=[0, 2, 4, 8],
        registered_at='2026-11-18T03:00:00+00:00')


def calendar(n=32):
    # Synthetic business-day clock, deliberately not an exchange-calendar fixture.
    return pd.bdate_range('2026-11-18', periods=n).strftime('%Y-%m-%d').tolist()


def cohort(day, sessions, index=0):
    selections = {name: ['sh' + str(600000+i+20*j) for i in range(20)]
        for j, name in enumerate(stats.forward.MODELS)}
    horizons = {}
    for h in (1, 3, 5):
        window = stats.target_window(day, sessions, h)
        if window['status'] != 'QUOTE_WINDOW_OBSERVED':
            continue
        models = {name: dict(selected_count=20, known_selected_targets=20,
            mean_canonical_quote_return=(index+1)*(j+1)*.001,
            mean_raw_quote_return=(index+1)*(j+1)*.0008,
            positive_canonical_quote_fraction=.5) for j, name in enumerate(stats.forward.MODELS)}
        horizons[str(h)] = dict(observation='synthetic/'+day+'/h'+str(h),
            asof=window['exit_date'], window=window,
            metrics=dict(models=models, paired_top_k_quotes_ready=True))
    return dict(status='AUDITED_SIGNAL', selections=selections, horizons=horizons)


def complete_stream(sessions):
    return {day: cohort(day, sessions, i) for i, day in enumerate(stats.scheduled_dates(sessions, settings()))}


class FourModelStatisticsTests(unittest.TestCase):
    def test_schedule_anchor_does_not_shift_to_first_successful_signal(self):
        sessions = calendar()
        cohorts = complete_stream(sessions)
        del cohorts[sessions[0]]
        result = stats.aggregate(sessions, cohorts, settings())
        self.assertEqual(result['scheduled_dates'], sessions[::5])
        self.assertEqual(result['by_horizon']['5']['cohorts'][0]['status'], 'MISSING_REGISTERED_SIGNAL')
        self.assertIsNone(result['by_horizon']['5']['statistics']['models']['asr']['mean_canonical_quote_return'])

    def test_h5_uses_first_to_sixth_subsequent_open(self):
        sessions = calendar()
        result = stats.aggregate(sessions, complete_stream(sessions), settings())
        row = result['by_horizon']['5']['cohorts'][0]
        self.assertEqual([row['window']['entry_date'], row['window']['exit_date']], [sessions[1], sessions[6]])
        self.assertEqual(result['by_horizon']['5']['cohorts'][1]['window']['entry_date'], sessions[6])

    def test_all_six_pair_differences_have_equal_cohort_weight(self):
        sessions = calendar(17)
        result = stats.aggregate(sessions, complete_stream(sessions), settings())
        summary = result['by_horizon']['5']['statistics']
        self.assertEqual(summary['paired_ready_cohorts'], 3)
        for j, name in enumerate(stats.forward.MODELS):
            self.assertAlmostEqual(summary['models'][name]['mean_canonical_quote_return'], .002*(j+1))
        self.assertEqual(len(summary['paired_differences']), 6)
        for left, right in stats.PAIRS:
            expected = .002*(stats.forward.MODELS.index(left)-stats.forward.MODELS.index(right))
            self.assertAlmostEqual(summary['paired_differences'][left+'_minus_'+right]['mean'], expected)

    def test_missing_fourth_model_selected_quote_blocks_every_pooled_model(self):
        sessions = calendar()
        cohorts = complete_stream(sessions)
        bad = cohorts[sessions[5]]['horizons']['5']['metrics']
        bad['paired_top_k_quotes_ready'] = False
        bad['models']['asr_no_upfrac_v85']['known_selected_targets'] = 19
        result = stats.aggregate(sessions, cohorts, settings())['by_horizon']['5']['statistics']
        self.assertEqual(result['missing_or_unresolved_mature_cohorts'], 1)
        self.assertTrue(all(row['mean_canonical_quote_return'] is None for row in result['models'].values()))
        self.assertTrue(all(row['mean'] is None and row['hac_main'] is None for row in result['paired_differences'].values()))

    def test_failed_capture_retains_mature_scheduled_row(self):
        sessions = calendar()
        cohorts = complete_stream(sessions)
        cohorts[sessions[5]] = dict(status='SOURCE_INCOMPLETE_NO_SIGNAL', selections=None, horizons={})
        rows = stats.aggregate(sessions, cohorts, settings())['by_horizon']['5']['cohorts']
        self.assertEqual(rows[1]['signal_date'], sessions[5])
        self.assertEqual(rows[1]['status'], 'SOURCE_INCOMPLETE_NO_SIGNAL')
        self.assertIsNone(rows[2]['selection_turnover_from_previous_scheduled_cohort']['asr'])

    def test_overlapping_signal_dates_are_retained_without_pooling(self):
        sessions = calendar()
        cohorts = complete_stream(sessions)
        cohorts[sessions[1]] = cohort(sessions[1], sessions, 999)
        result = stats.aggregate(sessions, cohorts, settings())
        self.assertEqual(result['secondary_signal_dates'], [sessions[1]])
        self.assertEqual(result['by_horizon']['5']['statistics']['paired_ready_cohorts'], 6)
        self.assertFalse(result['secondary_signal_dates_pooled'])

    def test_preanchor_context_does_not_create_a_signal(self):
        result = stats.aggregate(['2026-11-16', '2026-11-17'], {}, settings())
        self.assertEqual(result['status'], 'WAIT_PROSPECTIVE_ANCHOR')
        self.assertEqual(result['scheduled_dates'], [])
        self.assertTrue(all(not v['cohorts'] for v in result['by_horizon'].values()))

    def test_missing_anchor_or_duplicate_calendar_is_rejected(self):
        for sessions in [['2026-11-19'], ['2026-11-18', '2026-11-18']]:
            with self.subTest(sessions=sessions), self.assertRaises(ValueError):
                stats.scheduled_dates(sessions, settings())

    def test_first_mature_vintage_is_not_replaced_by_later_complete_or_profitable_one(self):
        sessions = calendar()
        with tempfile.TemporaryDirectory() as temp:
            observations = []
            for i, sign in [(0, -1), (1, 1)]:
                path = Path(temp)/str(i)
                path.write_text(str(sign))
                day = sessions[6+i]
                observations.append((path, dict(day=day, sessions=sessions[:7+i],
                    observed_at=day+'T16:00:00+08:00', synthetic_quote=sign,
                    synthetic_targets_complete=bool(i)), {}))
            selected = stats.first_mature_observation(list(reversed(observations)), sessions[0], sessions, 5)
            self.assertEqual(selected[0], observations[0][0])

    def test_vintage_selection_obeys_asof_and_hash_tie_break(self):
        sessions = calendar()
        with tempfile.TemporaryDirectory() as temp:
            observations = []
            for i in range(3):
                path = Path(temp)/str(i); path.write_text(str(i))
                index = 6 if i < 2 else 7
                observations.append((path, dict(day=sessions[index], sessions=sessions[:index+1],
                    observed_at=sessions[index]+'T16:00:00+08:00'), {}))
            chosen = stats.first_mature_observation(observations, sessions[0], sessions[:7], 5)
            self.assertEqual(chosen[0], min(observations[:2], key=lambda r: stats.sha(r[0]))[0])
            self.assertIsNone(stats.first_mature_observation(observations, sessions[0], sessions[:6], 5))

    def test_hac_uses_cohort_dependence_and_independent_bartlett_matrix(self):
        sessions = calendar(126)
        result = stats.aggregate(sessions, complete_stream(sessions), settings())['by_horizon']['5']['statistics']
        n = result['paired_ready_cohorts']
        differences = -np.arange(1, n+1)*.001
        centered = differences-differences.mean()
        item = result['paired_differences']['asr_minus_ridge']
        q = item['hac_main']['lags']
        for lag in [q, 0, 2, 4, 8]:
            matrix = np.maximum(0., 1-np.abs(np.arange(n)[:,None]-np.arange(n)[None,:])/(lag+1))
            expected = np.sqrt(centered@matrix@centered)/n
            actual = item['hac_main'] if lag == q else item['hac_sensitivity'][str(lag)]
            self.assertAlmostEqual(actual['standard_error'], expected, places=14)
        self.assertIsNone(result['p_value']); self.assertIsNone(result['confidence_interval'])
        self.assertFalse(result['significance_claim']); self.assertFalse(result['model_promotion_allowed'])

    def test_below_inherited_120_session_gate_se_is_null(self):
        sessions = calendar(119)
        result = stats.aggregate(sessions, complete_stream(sessions), settings())['by_horizon']['5']['statistics']
        self.assertIsNotNone(result['paired_differences']['asr_minus_ridge']['mean'])
        self.assertIsNone(result['paired_differences']['asr_minus_ridge']['hac_main'])

    def test_short_selection_is_never_a_full_top20_comparison(self):
        sessions = calendar()
        cohorts = complete_stream(sessions)
        cohorts[sessions[0]]['horizons']['5']['metrics']['models']['asr']['selected_count'] = 19
        result = stats.aggregate(sessions, cohorts, settings())['by_horizon']['5']['statistics']
        self.assertFalse(result['complete_mature_stream'])

    def test_nonfinite_ready_metrics_and_changed_window_are_rejected(self):
        sessions = calendar()
        for mode in ['nonfinite', 'window']:
            cohorts = complete_stream(sessions)
            value = cohorts[sessions[0]]['horizons']['5']
            if mode == 'nonfinite':
                value['metrics']['models']['asr']['mean_canonical_quote_return'] = float('nan')
            else:
                value['window'] = deepcopy(value['window']);value['window']['exit_date'] = sessions[5]
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                stats.aggregate(sessions, cohorts, settings())

    def test_source_audit_gate_precedes_signal_or_return_reading(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); (root/'signal.json').write_text('{}')
            profile = dict(registered_at='2026-11-18T04:00:00+00:00', report_directory='public',
                data_directory='data', signal='signal.json')
            with patch.object(stats, 'ROOT', root), patch.object(stats.forward, 'load_profile', return_value=(profile, {})), \
                 patch.object(stats.gate, 'validated_audit', side_effect=ValueError('missing real audit')), \
                 patch.object(stats.forward, 'signal_inputs') as inputs:
                with self.assertRaisesRegex(ValueError, 'missing real audit'):
                    stats.verified_cohort('synthetic', calendar(), settings())
                inputs.assert_not_called()

    def test_cohort_registered_before_statistics_is_rejected(self):
        profile = dict(registered_at='2026-11-18T02:00:00+00:00')
        with patch.object(stats.forward, 'load_profile', return_value=(profile, {})), \
             self.assertRaisesRegex(ValueError, 'predates'):
            stats.verified_cohort('synthetic', calendar(), settings())

    def verified_fixture(self, root, later_repair=False):
        sessions = calendar(9)
        signal_day = sessions[0]
        profile = dict(day=signal_day, registered_at='2026-11-18T04:00:00+00:00',
            report_directory='public', data_directory='data', signal='public/signal.json')
        (root/'public').mkdir()
        (root/'public/signal.json').write_text('{}')
        (root/'public/signal_audit_v87.json').write_text('{}')
        symbols = ['sh'+str(600000+i) for i in range(80)]
        rankings = {}
        for j, name in enumerate(stats.forward.MODELS):
            order = symbols[j*20:]+symbols[:j*20]
            rankings[name] = pd.DataFrame(dict(date=signal_day, symbol=order, score=np.arange(80, 0, -1)))
        observations = {}
        for i in ([6, 7] if later_repair else [6]):
            public = root/'public/observations'/sessions[i]
            public.mkdir(parents=True)
            path = public/'observation.json';path.write_text(str(i))
            record = dict(day=sessions[i], sessions=sessions[:i+1], observed_at=sessions[i]+'T16:00:00+08:00')
            sources = {s: dict(ok=True, bars='synthetic/'+str(i)+'/'+s) for s in symbols}
            observations[path] = (record, sources)
        bars = pd.DataFrame(dict(date=sessions[:7], open=np.arange(10., 17.),
            raw_open=np.arange(10., 17.), volume=1000.))

        def parquet(path):
            value = bars.copy()
            if later_repair and str(path).endswith('/6/sh600000'):
                value.loc[6, 'open'] = float('nan')
            return value
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(stats, 'ROOT', root))
        stack.enter_context(patch.object(stats.forward, 'load_profile', return_value=(profile, {})))
        stack.enter_context(patch.object(stats.gate, 'validated_audit', return_value=dict(evidence_sha256={'synthetic':'only'})))
        signal = dict(signal_date=signal_day, generated_at=signal_day+'T16:00:00+08:00', benchmark_sessions=[signal_day])
        stack.enter_context(patch.object(stats.forward, 'signal_inputs', return_value=(signal, rankings, symbols)))
        stack.enter_context(patch.object(stats.observation, 'validated_observation', side_effect=lambda path,*args: observations[path]))
        stack.enter_context(patch.object(stats, 'risk_vintage', return_value={}))
        loads = stack.enter_context(patch.object(stats.pd, 'read_parquet', side_effect=parquet))
        return sessions, loads

    def test_verified_adapter_shares_one_parquet_read_across_three_horizons(self):
        with tempfile.TemporaryDirectory() as temp:
            sessions, loads = self.verified_fixture(Path(temp))
            result = stats.verified_cohort('synthetic', sessions, settings())
            self.assertEqual(loads.call_count, 80)
            self.assertEqual(set(result['horizons']), {'1', '3', '5'})
            for h in ['1', '3', '5']:
                self.assertTrue(result['horizons'][h]['metrics']['paired_top_k_quotes_ready'])
            self.assertAlmostEqual(result['horizons']['5']['metrics']['models']['asr']['mean_canonical_quote_return'], 16/11-1)

    def test_verified_adapter_preserves_missing_first_vintage_despite_later_repair(self):
        with tempfile.TemporaryDirectory() as temp:
            sessions, loads = self.verified_fixture(Path(temp), later_repair=True)
            result = stats.verified_cohort('synthetic', sessions, settings())
            self.assertEqual(loads.call_count, 80)
            self.assertEqual(result['horizons']['5']['asof'], sessions[6])
            self.assertFalse(result['horizons']['5']['metrics']['paired_top_k_quotes_ready'])
            self.assertTrue(all(v['mean_canonical_quote_return'] is None for v in result['horizons']['5']['metrics']['models'].values()))


if __name__ == '__main__':
    unittest.main()
