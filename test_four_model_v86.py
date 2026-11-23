"""New v86 invariants only; no historical labels, network, or old suite runs."""
from datetime import datetime, timezone
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_akshare_router_live as router
import asr_four_model_forward_v86 as forward
import asr_four_model_observation_v86 as observation
from asr_forward_v53 import score_same_input
from asr_quote_eval_v81 import collect_originals, quote_target

SPEC = json.loads((forward.ROOT / 'research/asr_v85_upfrac_ablation.json').read_text())
SYMBOLS = ['sh600000', 'sh600001', 'sh600002', 'sz000001', 'sz000002', 'sz000003']


class Predictor:
    def predict(self, matrix):
        # Return float32, including ties, to check explicit float64 serialization.
        return matrix.iloc[:, 0].to_numpy(dtype='float32')


def sample_panel():
    panel = pd.DataFrame({c:np.array([1, 2, 2, 3, 4, 5], dtype='float32') for c in SPEC['original_features']})
    return panel.assign(date='2026-11-18', symbol=SYMBOLS, turnover20=40_000_000.)


def bundles():
    return {n:dict(features=SPEC['candidate_features'] if n == forward.MODELS[-1] else SPEC['original_features'],
                   model=Predictor()) for n in forward.MODELS}


def ranked():
    result = {}
    for i, name in enumerate(forward.MODELS):
        symbols = SYMBOLS[i:] + SYMBOLS[:i]
        result[name] = pd.DataFrame(dict(date='2026-11-18', symbol=symbols, score=list(range(6, 0, -1))))
    return result


def targets():
    return {s:dict(canonical_open_return=r, raw_open_return=r / 2) for s,r in zip(SYMBOLS, [.1, -.1, .2, -.2, .05, 0])}


class FourModelTests(unittest.TestCase):
    def test_same_float32_original_scores_and_float64_csv_values(self):
        panel, models = sample_panel(), bundles()
        actual = forward.score_four(panel, models, SPEC['original_features'], SPEC['candidate_features'])
        expected = score_same_input(panel, {n:models[n] for n in forward.MODELS[:3]})
        for name in forward.MODELS[:3]:
            pd.testing.assert_frame_equal(actual[name], expected[name], check_exact=True)
            self.assertEqual(actual[name].score.dtype, np.dtype('float64'))
        self.assertEqual(actual['asr'].symbol.iloc[3:5].tolist(), SYMBOLS[1:3])

    def test_refuses_precision_schema_identity_and_partial_models(self):
        base = sample_panel()
        bad_panels = [base.assign(body=base.body.astype('float64')), pd.concat([base, base.iloc[[0]]]),
                      base.assign(date=['2026-11-17'] + ['2026-11-18'] * 5), base.iloc[::-1]]
        for panel in bad_panels:
            with self.subTest(kind=str(panel.shape)), self.assertRaises(ValueError):
                forward.score_four(panel, bundles(), SPEC['original_features'], SPEC['candidate_features'])
        models = bundles(); del models[forward.MODELS[-1]]
        with self.assertRaises(ValueError):
            forward.score_four(base, models, SPEC['original_features'], SPEC['candidate_features'])
        models = bundles(); models['asr']['features'] = SPEC['original_features'][::-1]
        with self.assertRaises(ValueError):
            forward.score_four(base, models, SPEC['original_features'], SPEC['candidate_features'])

    def test_rejects_nonfinite_scores(self):
        panel = sample_panel(); panel.loc[0, 'body'] = np.inf
        with self.assertRaises(ValueError):
            forward.score_four(panel, bundles(), SPEC['original_features'], SPEC['candidate_features'])

    def test_one_missing_new_candidate_selection_blocks_all_four(self):
        rows = targets(); rows[SYMBOLS[3]] = dict(canonical_open_return=None, raw_open_return=None)
        result = forward.quote_metrics(ranked(), rows, 1)
        self.assertEqual(result['required_union_count'], 4)
        self.assertFalse(result['paired_top_k_quotes_ready'])
        for model in result['models'].values():
            self.assertIsNone(model['mean_canonical_quote_return'])
            self.assertIsNone(model['positive_canonical_quote_fraction'])
            self.assertIsNone(model['all_candidate_rank_ic'])
        self.assertEqual(set(result['paired_differences'].values()), {None})

    def test_hand_calculated_four_way_metrics(self):
        result = forward.quote_metrics(ranked(), targets(), 1)
        self.assertTrue(result['paired_top_k_quotes_ready'])
        for name, value in zip(forward.MODELS, [.1, -.1, .2, -.2]):
            self.assertAlmostEqual(result['models'][name]['mean_canonical_quote_return'], value)
            self.assertEqual(result['models'][name]['positive_canonical_quote_fraction'], float(value > 0))
        self.assertAlmostEqual(result['paired_differences']['asr_minus_asr_no_upfrac_v85'], .3)
        self.assertEqual(len(result['paired_differences']), 6)
        # asr score ranks [6,5,4,3,2,1], return ranks [5,2,6,1,4,3].
        self.assertAlmostEqual(result['models']['asr']['all_candidate_rank_ic'], 1 - 6 * 26 / (6 * 35))
        self.assertIsNone(result['qualified_win_rate'])

    def test_missing_unselected_blocks_rank_ic_but_keeps_paired_top(self):
        rows = targets(); rows[SYMBOLS[-1]] = dict(canonical_open_return=None, raw_open_return=None)
        result = forward.quote_metrics(ranked(), rows, 1)
        self.assertTrue(result['paired_top_k_quotes_ready'])
        self.assertTrue(all(r['all_candidate_rank_ic'] is None for r in result['models'].values()))

    def test_constant_returns_or_scores_have_no_rank_ic(self):
        rows = {s:dict(canonical_open_return=.1, raw_open_return=.1) for s in SYMBOLS}
        self.assertTrue(all(r['all_candidate_rank_ic'] is None for r in forward.quote_metrics(ranked(), rows, 1)['models'].values()))
        ranks = ranked(); ranks['asr'] = ranks['asr'].assign(score=1).sort_values('symbol')
        self.assertIsNone(forward.quote_metrics(ranks, targets(), 1)['models']['asr']['all_candidate_rank_ic'])

    def test_dropped_unpaired_nonfinite_unsorted_or_foreign_targets_rejected(self):
        rows = targets(); del rows[SYMBOLS[-1]]
        bad = [rows]
        for values in [(None, .1), (.1, None), (np.nan, .1), (.1, np.inf)]:
            rows = targets(); rows[SYMBOLS[0]] = dict(zip(['canonical_open_return', 'raw_open_return'], values)); bad.append(rows)
        for rows in bad:
            with self.assertRaises(ValueError): forward.quote_metrics(ranked(), rows, 1)
        ranks = ranked(); ranks['asr'] = ranks['asr'].iloc[::-1]
        with self.assertRaises(ValueError): forward.quote_metrics(ranks, targets(), 1)
        ranks = ranked(); ranks['asr'].loc[0, 'date'] = '2026-11-17'
        with self.assertRaises(ValueError): forward.quote_metrics(ranks, targets(), 1)

    def test_each_signal_has_an_independent_observation_namespace(self):
        profiles = [dict(day=d, data_directory='data_research/asr_v86/cohorts/' + d,
                         report_directory='reports_v3/asr_v86/cohorts/' + d) for d in ['2026-11-18', '2026-11-19']]
        left, right = [observation.observation_paths(p, '2026-11-20') for p in profiles]
        self.assertTrue(all(a != b for a,b in zip(left, right)))
        self.assertTrue(all('asr_v81' not in str(p) for p in left[:2]))
        with self.assertRaises(ValueError): observation.observation_paths(profiles[0], '2026-11-17')

    def test_real_before_close_gate_precedes_context_or_network(self):
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026, 11, 18, 2, 30, tzinfo=timezone.utc)
        with patch.object(forward, 'datetime', Clock), patch.object(forward, 'current_context') as context:
            with self.assertRaises(ValueError): forward.prepare('2026-11-18', 'unused')
            context.assert_not_called()

    def test_new_candidate_cannot_enter_previous_signal_day(self):
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026, 11, 17, 8, 0, tzinfo=timezone.utc)
        registry = dict(earliest_signal_date='2026-11-18', registered_at='2026-11-18T02:00:00+00:00')
        with patch.object(forward, 'datetime', Clock), patch.object(forward, 'load_registry', return_value=registry), patch.object(forward, 'current_context') as context:
            with self.assertRaises(ValueError): forward.prepare('2026-11-17', 'unused')
            context.assert_not_called()

    def test_h1_uses_second_future_open_and_missing_exact_bar_is_unknown(self):
        signal = dict(signal_date='2026-11-18', generated_at='2026-11-18T08:00:00+00:00')
        sessions = ['2026-11-18', '2026-11-19', '2026-11-20']
        bars = pd.DataFrame(dict(date=sessions, open=[9., 10., 11.], raw_open=[9., 20., 21.], volume=[1, 1, 1]))
        result = quote_target(signal, sessions, bars, '2026-11-20T08:00:00+00:00', 1, {})
        self.assertAlmostEqual(result['canonical_open_return'], .1)
        self.assertAlmostEqual(result['raw_open_return'], .05)
        self.assertEqual(result['execution_status'], 'UNRESOLVED_NO_EXECUTION_EVIDENCE')
        result = quote_target(signal, sessions, bars.iloc[[0, 2]], '2026-11-20T08:00:00+00:00', 1, {})
        self.assertIsNone(result['canonical_open_return'])

    def test_original_denominator_retained_on_budget_exhaustion(self):
        with tempfile.TemporaryDirectory() as temp:
            rows, calls = collect_originals(SYMBOLS, {}, Path(temp), '2026-11-18', 0)
        self.assertEqual([r['symbol'] for r in rows], SYMBOLS)
        self.assertEqual(calls, 0)
        self.assertTrue(all(not r['ok'] for r in rows))

    def test_incomplete_capture_keeps_all_identities_and_emits_no_signal(self):
        import asr_forward_akshare_v80 as old_forward
        from contextlib import ExitStack
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026, 11, 18, 8, 0, tzinfo=timezone.utc)
        spec = dict(day='2026-11-18', registered_at='2026-11-18T07:30:00+00:00',
                    maximum_http_requests=0, factor_profile=None)
        eligible = [dict(symbol=s, name='synthetic') for s in SYMBOLS]
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            stack.enter_context(patch.object(forward, 'ROOT', root))
            stack.enter_context(patch.object(old_forward, 'ROOT', root))
            stack.enter_context(patch.object(forward, 'datetime', Clock))
            stack.enter_context(patch.object(forward, 'load_profile', return_value=(spec, {})))
            stack.enter_context(patch.object(forward, 'current_context', return_value=(eligible, None, {})))
            stack.enter_context(patch.object(forward, 'load_cache', return_value=None))
            with self.assertRaisesRegex(ValueError, 'no partial-pool signal'):
                forward.run('unused')
            _, public, _ = forward.paths(spec['day'])
            self.assertFalse((public / 'signal.json').exists())
            rows = json.loads((public / 'sources.json').read_text())
            self.assertEqual([r['symbol'] for r in rows], SYMBOLS)
            self.assertEqual(json.loads((public / 'failed_capture.json').read_text())['known_sources'], 0)

    def test_namespaced_pending_observation_round_trip_and_foreign_profile_rejected(self):
        # Persist and validate the new workflows, with only external context/commit
        # checks replaced. No synthetic timestamp is emitted as market evidence.
        import asr_forward_akshare_v80 as old_forward
        import asr_quote_eval_v81 as old_observation
        from contextlib import ExitStack
        day = '2026-11-18'
        profile_path = 'profile.json'
        profile = dict(day=day, signal='signal.json', data_directory='data/cohort',
                       report_directory='reports/cohort', _protocol=profile_path)
        signal = dict(signal_date=day, generated_at='2026-11-18T08:00:00+00:00', benchmark_sessions=[day])
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026, 11, 18, 8, 30, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            stack.enter_context(patch.object(observation, 'ROOT', root))
            stack.enter_context(patch.object(old_forward, 'ROOT', root))
            stack.enter_context(patch.object(old_observation, 'ROOT', root))
            stack.enter_context(patch.object(observation, 'datetime', Clock))
            stack.enter_context(patch.object(observation, 'load_profile', return_value=profile))
            stack.enter_context(patch.object(observation, 'signal_inputs', return_value=(signal, ranked(), SYMBOLS)))
            stack.enter_context(patch.object(observation, 'committed'))
            stack.enter_context(patch.object(old_observation, 'committed'))
            benchmark = pd.DataFrame(dict(date=[day]))
            audit = dict(current_universe='universe.json', current_universe_sha256='synthetic')
            stack.enter_context(patch.object(observation, 'current_context', return_value=([], benchmark, audit)))
            stack.enter_context(patch.object(observation, 'bound_context', return_value=(benchmark, audit, {}, {})))
            files = {profile_path:profile, 'signal.json':signal, 'context.json':dict(report_directory='context'),
                     'context/summary.json':{}, 'context/context_audit.json':{}, 'universe.json':[]}
            for name, value in files.items():
                path = root / name; path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
            contract = observation.prepare(profile_path, day, 'context.json')
            observed = observation.observe(str(contract.relative_to(root)))
            saved, rows = observation.validated_observation(observed, profile_path, profile, signal, SYMBOLS)
            self.assertEqual(saved['requested'], 6)
            self.assertEqual(saved['unknown_sources'], 6)
            self.assertEqual(set(rows), set(SYMBOLS))
            result = observation.evaluate(profile_path)
            output = json.loads(result.read_text())
            self.assertEqual(output['signal_days'], 1)
            self.assertEqual(output['observation_vintages'], 1)
            self.assertEqual([r['ready_targets'] for r in output['results']], [0, 0, 0])
            self.assertTrue(all(len(r['metrics']['models']) == 4 for r in output['results']))
            self.assertIsNone(output['qualified_win_rate'])
            with self.assertRaises(ValueError):
                observation.validated_observation(observed, 'other_profile.json', profile, signal, SYMBOLS)
            # Evidence/source mutation fails before it can change a denominator.
            path = root / saved['sources_file']
            contents = json.loads(path.read_text()); path.write_text(json.dumps(contents[:-1]))
            with self.assertRaises(ValueError):
                observation.validated_observation(observed, profile_path, profile, signal, SYMBOLS)

    def test_timeout_reaps_before_next_source_and_circuit_skips_it_next_identity(self):
        events, processes = [], []
        def provider(directory, name, symbol, start, end):
            events.append((symbol, name))
            if name == 'akshare_eastmoney':
                child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
                processes.append(child)
                self.assertFalse(router.base.bounded_wait(child, .05))
                self.assertIsNotNone(child.poll())
                return dict(provider=name, ok=False, category='UNAVAILABLE', error_type='HARD_DEADLINE', child_reaped=True)
            self.assertTrue(all(p.poll() is not None for p in processes))
            path = Path(directory).parent / 'backup.bin'; path.write_bytes(b'synthetic source')
            return dict(provider=name, symbol=symbol, ok=True, bars=str(path), bars_sha256=router.sha(path))
        try:
            with tempfile.TemporaryDirectory() as temp, patch.object(router, 'run_provider', side_effect=provider):
                client = router.DataRouter(temp)
                for symbol in SYMBOLS[:2]:
                    selected, receipt = client.fetch(symbol, '2025-01-01', '2026-11-18')
                    self.assertEqual(selected['provider'], 'akshare_sina')
                self.assertTrue(receipt['attempts'][0]['skipped'])
            self.assertEqual(events, [(SYMBOLS[0], 'akshare_eastmoney'), (SYMBOLS[0], 'akshare_sina'), (SYMBOLS[1], 'akshare_sina')])
        finally:
            for process in processes:
                if process.poll() is None: process.kill()
                process.wait()


if __name__ == '__main__':
    unittest.main()
