"""Independent audit invariants; fixtures never become prospective market evidence."""
from datetime import datetime, timezone
from pathlib import Path
import copy
import json
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_signal_audit_v87 as audit
import asr_four_model_gate_v87 as gate
from test_four_model_v86 import SPEC, bundles, sample_panel
import joblib
import shutil
from contextlib import ExitStack

ROOT = audit.ROOT
EAST = ROOT / 'data_research/asr_v79/akshare_router_20261117/akshare_eastmoney/sh600000/akshare_eastmoney'
SINA = ROOT / 'data_research/asr_v79/sina_compat_new_pilot_20261117/sz002385/akshare_sina'


def rows(directory):
    return [dict(request=json.loads(p.read_text()), receipt=json.loads(p.with_name('receipt.json').read_text()),
                 file=p.with_name('response.bin')) for p in sorted((directory / 'http').glob('*/request.json'))]


def save(root, name, value):
    p = root / name; p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, ensure_ascii=False)); return p


def live_fixture(root):
    symbol, day = 'sh600000', '2026-11-17'
    directory = root / 'data/cohort'; public = root / 'reports/cohort'
    worker = directory / 'live/vendor' / symbol / 'akshare_eastmoney'
    worker.mkdir(parents=True)
    shutil.copyfile(EAST / 'bars.parquet', worker / 'bars.parquet')
    source = pd.read_parquet(worker / 'bars.parquet')
    for row in rows(EAST):
        number = row['request']['sequence']; location = worker / ('http/%02d' % number)
        request = dict(row['request'], started_at='2026-11-17T07:40:00+00:00')
        save(root, str((location / 'request.json').relative_to(root)), request)
        shutil.copyfile(row['file'], location / 'response.bin')
        receipt = dict(row['receipt'], started_at=request['started_at'], finished_at='2026-11-17T07:40:01+00:00')
        save(root, str((location / 'receipt.json').relative_to(root)), receipt)
    selected = dict(provider='akshare_eastmoney', symbol=symbol, ok=True, bars=str(worker / 'bars.parquet'),
                    bars_sha256=audit.sha(worker / 'bars.parquet'), provider_name='浦发银行')
    save(root, str((worker / 'result.json').relative_to(root)), selected)
    save(root, str((worker / 'worker_request.json').relative_to(root)), dict(directory=str(worker.resolve()),
         provider='akshare_eastmoney', symbol=symbol, start='2025-01-01', end=day))
    save(root, str((worker.parent / 'route.json').relative_to(root)), dict(symbol=symbol, ok=True,
         whole_pair_from_one_provider=True, selected_provider='akshare_eastmoney', attempts=[selected], unavailable_for_remainder_of_run={}))
    factor_worker = directory / 'live/factors' / symbol
    original_factor = ROOT / 'data_research/asr_v79/akshare_router_20261117/akshare_sina/sh600000/akshare_sina/http/05/response.bin'
    request = dict(sequence=1, started_at='2026-11-17T07:41:00+00:00', method='GET', params=None,
                   url='https://finance.sina.com.cn/realstock/company/sh600000/hfq.js')
    first = factor_worker / 'http/01'
    save(root, str((first / 'request.json').relative_to(root)), request)
    shutil.copyfile(original_factor, first / 'response.bin')
    save(root, str((first / 'receipt.json').relative_to(root)), dict(request, retries=0, redirects_followed=0,
         finished_at='2026-11-17T07:41:01+00:00', ok=True, http_status=200, response_sha256=audit.sha(first / 'response.bin')))
    events = audit.factors(original_factor.read_text(), symbol)
    events.to_parquet(factor_worker / 'factors.parquet', index=False)
    save(root, str((factor_worker / 'result.json').relative_to(root)), dict(ok=True, symbol=symbol,
         source_response=str(first / 'response.bin'), source_response_sha256=audit.sha(first / 'response.bin'),
         factors=str(factor_worker / 'factors.parquet'), factors_sha256=audit.sha(factor_worker / 'factors.parquet')))
    expected = audit.canonical(source, events, day)
    destination = directory / 'live/canonical' / symbol; destination.mkdir(parents=True)
    expected.to_parquet(destination / 'bars.parquet', index=False)
    record = dict(symbol=symbol, start='2025-01-01', end=day, ok=True, raw_provider='akshare_eastmoney',
         factor_provider='akshare_sina', adjustment='raw_OHLC_times_asof_unrounded_Sina_hfq_factor', provider_name='浦发银行',
         raw_source_sha256=selected['bars_sha256'], factor_origin='NEW_BOUNDED_SINA_FACTOR_CALL',
         factor_source_sha256=audit.sha(first / 'response.bin'), bars=str(destination / 'bars.parquet'),
         bars_sha256=audit.sha(destination / 'bars.parquet'), rows=len(expected))
    save(root, str((destination / 'result.json').relative_to(root)), record)
    return dict(record, source_mode='ASRDataClient'), expected, directory, public


class SignalAuditTests(unittest.TestCase):
    def test_factor_parser_rejects_wrong_identity_duplicate_and_executable_text(self):
        valid = 'var sh600000hfq={"data":[{"d":"2026-01-01","f":"1.1234567890123"}]};'
        self.assertEqual(audit.factors(valid, 'sh600000').factor.iloc[0], 1.1234567890123)
        for text, symbol in [(valid, 'sz000001'), (valid + 'alert(1)', 'sh600000'),
                             ('var sh600000hfq={"data":[["2026-01-01",1],["2026-01-01",2]]}', 'sh600000'),
                             ('var sh600000hfq={"data":[["2026-01-01",0]]}', 'sh600000')]:
            with self.assertRaises(ValueError): audit.factors(text, symbol)

    def test_backward_asof_and_unrounded_multiplication(self):
        raw = pd.DataFrame(dict(date=['2026-11-16','2026-11-17','2026-11-18'], volume=[100,100,100], amount=[1e5,1e5,1e5]))
        for col in ['open','close','high','low']:
            raw['raw_' + col] = [10.,11.,12.]; raw[col] = 0.
        events = pd.DataFrame(dict(date=['2026-11-15','2026-11-18','2026-11-19'], factor=[1.123456789,2.123456789,99.]))
        result = audit.canonical(raw, events, '2026-11-18')
        np.testing.assert_array_equal(result.open, np.multiply(raw.raw_open, [1.123456789,1.123456789,2.123456789]))
        with self.assertRaisesRegex(ValueError, 'backward filling'):
            audit.canonical(raw, events.iloc[1:], '2026-11-18')

    def test_saved_eastmoney_bytes_rebuild_the_entire_source_pair(self):
        expected = pd.read_parquet(EAST / 'bars.parquet')
        actual, name = audit.raw_pair(rows(EAST), 'akshare_eastmoney', 'sh600000', '2025-01-01', '2026-11-17')
        pd.testing.assert_frame_equal(actual, expected, check_exact=True)
        self.assertEqual(name, '浦发银行')

    def test_saved_sina_bytes_rebuild_the_entire_source_pair(self):
        expected = pd.read_parquet(SINA / 'bars.parquet')
        actual, name = audit.raw_pair(rows(SINA), 'akshare_sina', 'sz002385', '2025-01-01', '2026-11-17')
        pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=True)
        self.assertIsNone(name)

    def test_eastmoney_request_identity_window_and_units_are_checked(self):
        captured = rows(EAST)
        for key,value in [('secid','0.000001'),('end','20261116')]:
            modified = copy.deepcopy(captured); modified[0]['request']['params'][key] = value
            with self.assertRaises(ValueError): audit.raw_pair(modified, 'akshare_eastmoney', 'sh600000', '2025-01-01', '2026-11-17')
        raw = pd.DataFrame(dict(date=['2026-11-17'], open=[10.], close=[10.], high=[10.1], low=[9.9], volume=[1.], amount=[1e8]))
        with self.assertRaisesRegex(ValueError, 'units disagree'): audit.validated_pair(raw, raw, '2026-11-17')

    def test_timestamp_clock_rejects_intraday_wrong_day_and_order(self):
        for value in ['2026-11-18T06:59:00+00:00', '2026-11-17T08:00:00+00:00']:
            with self.assertRaises(ValueError): audit.clock(value, '2026-11-18')
        with self.assertRaises(ValueError):
            audit.clock('2026-11-18T08:00:00+00:00', '2026-11-18', latest=datetime(2026,11,18,7,45,tzinfo=timezone.utc))

    def test_http_receipt_hash_failure_is_not_a_successful_response(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(audit, 'ROOT', Path(temp)):
            root = Path(temp); worker = root / 'worker'; first = worker / 'http/01'
            request = dict(sequence=1, started_at='2026-11-18T07:40:00+00:00', method='GET',
                           url='https://push2his.eastmoney.com/api/qt/stock/kline/get', params={})
            save(root, 'worker/http/01/request.json', request)
            receipt = dict(request, finished_at='2026-11-18T07:40:01+00:00', retries=0, redirects_followed=0,
                           ok=True, http_status=200, response_sha256='wrong')
            save(root, 'worker/http/01/receipt.json', receipt); (first / 'response.bin').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'Changed evidence'):
                audit.http_rows(worker, 'akshare_eastmoney', 'sh600000', '2026-11-18', None, None, {})

    def test_deadline_can_leave_failed_partial_http_without_becoming_selected(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(audit, 'ROOT', Path(temp)):
            root = Path(temp); worker = root / 'worker'
            save(root, 'worker/http/01/request.json', dict(sequence=1, started_at='2026-11-18T07:40:00+00:00', method='GET',
                 url='https://push2his.eastmoney.com/api/qt/stock/kline/get', params={}))
            save(root, 'worker/deadline.json', dict(child_reaped=True))
            result, count = audit.http_rows(worker, 'akshare_eastmoney', 'sh600000', '2026-11-18', None, None, {}, successful=False)
            self.assertEqual(result, []); self.assertEqual(count, 1)
            with self.assertRaises(ValueError): audit.http_rows(worker, 'akshare_eastmoney', 'sh600000', '2026-11-18', None, None, {})

    def test_independent_ranker_matches_dtype_and_tie_order(self):
        actual = audit.ranked(sample_panel(), bundles(), SPEC['original_features'], SPEC['candidate_features'])
        expected = audit.forward.score_four(sample_panel(), bundles(), SPEC['original_features'], SPEC['candidate_features'])
        for name in audit.forward.MODELS: pd.testing.assert_frame_equal(actual[name], expected[name], check_exact=True)

    def test_gate_refuses_absent_audit_before_observation(self):
        with patch.object(gate, 'validated_audit', side_effect=ValueError('missing audit')), patch.object(gate.observation, 'prepare') as prepare:
            with self.assertRaises(ValueError): gate.prepare('profile', '2026-11-18', 'context')
            prepare.assert_not_called()

    def test_missing_source_cannot_reduce_the_original_denominator(self):
        with patch.object(audit.forward, 'load_cache') as cache:
            with self.assertRaisesRegex(ValueError, 'original source identity denominator'):
                audit.rebuild_panel([dict(symbol='sh600000', ok=True)],
                    [dict(symbol='sh600000'), dict(symbol='sz000001')], {}, Path('.'), {}, None)
            cache.assert_not_called()

    def test_gate_rechecks_manifest_and_refuses_post_audit_mutation(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(audit, 'ROOT', Path(temp)), patch.object(audit, 'committed'):
            root = Path(temp); public = root / 'reports'
            save(root, 'profile.json', {}); save(root, 'signal.json', {}); save(root, audit.PROTOCOL, {})
            evidence = {p:audit.sha(p) for p in ['profile.json', 'signal.json', audit.PROTOCOL]}
            receipt = dict(status='PASS_V87_FOUR_MODEL_SIGNAL_SOURCE_MATRIX_RANKINGS', protocol='profile.json',
                protocol_sha256=evidence['profile.json'], signal='signal.json', signal_sha256=evidence['signal.json'],
                audit_protocol=audit.PROTOCOL, audit_protocol_sha256=evidence[audit.PROTOCOL], evidence_sha256=evidence)
            save(root, 'reports/signal_audit_v87.json', receipt)
            with patch.object(audit.forward, 'load_profile', return_value=(dict(day='2026-11-18', signal='signal.json'), {})), patch.object(audit.forward, 'paths', return_value=(None, public, None)):
                self.assertEqual(gate.validated_audit('profile.json'), receipt)
                save(root, 'signal.json', dict(changed=True))
                with self.assertRaises(ValueError): gate.validated_audit('profile.json')


    def test_live_receipt_to_canonical_price_round_trip(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(audit, 'ROOT', Path(temp).resolve()):
            root = Path(temp).resolve()
            record, expected, directory, _ = live_fixture(root)
            spec = dict(day='2026-11-17', history_start='2025-01-01', registered_at='2026-11-17T07:30:00+00:00')
            actual, name, count = audit.live_source(record, spec, directory, {}, {}, {p:0 for p in audit.PROVIDERS},
                                                   datetime(2026,11,17,8,tzinfo=timezone.utc))
            pd.testing.assert_frame_equal(actual, expected, check_exact=True)
            self.assertEqual(count, 3); self.assertEqual(name, '浦发银行')
            changed = dict(record, bars_sha256='wrong')
            with self.assertRaisesRegex(ValueError, 'Canonical receipt changed'):
                audit.live_source(changed, spec, directory, {}, {}, {p:0 for p in audit.PROVIDERS},
                                  datetime(2026,11,17,8,tzinfo=timezone.utc))

    def test_full_signal_audit_round_trip_and_gate_on_temporary_fixture(self):
        # Historical response bytes + synthetic metadata exercise the new workflow;
        # this test cannot emit a real dated signal or a persistent audit pass.
        class Clock(datetime):
            @staticmethod
            def now(tz): return datetime(2026,11,17,9,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp).resolve()
            stack.enter_context(patch.object(audit, 'ROOT', root))
            stack.enter_context(patch.object(audit, 'committed'))
            stack.enter_context(patch.object(audit, 'datetime', Clock))
            record, bars, directory, public = live_fixture(root)
            profile_path = 'profile.json'
            spec = dict(day='2026-11-17', history_start='2025-01-01', registered_at='2026-11-17T07:30:00+00:00',
                        context_protocol='context.json', frozen_sha256={}, signal='reports/cohort/signal.json', maximum_http_requests=3)
            eligible = [dict(symbol='sh600000', name='浦发银行')]
            stack.enter_context(patch.object(audit.forward, 'load_cache', return_value=None))
            panel, exclusions, calls, _ = audit.rebuild_panel([record], eligible, spec, directory, {}, datetime(2026,11,17,8,tzinfo=timezone.utc))
            self.assertEqual(len(panel), 1); self.assertEqual(exclusions, [])
            model_paths = {}
            for name, bundle in bundles().items():
                target = root / ('models/' + name + '.joblib'); target.parent.mkdir(parents=True, exist_ok=True)
                joblib.dump(bundle, target); model_paths[name] = str(target.relative_to(root))
            spec['models'] = model_paths
            registry = dict(original_features=SPEC['original_features'], candidate_features=SPEC['candidate_features'],
                            frozen_sha256={p:audit.sha(p) for p in model_paths.values()})
            save(root, profile_path, spec); save(root, audit.forward.REGISTRY, registry)
            save(root, audit.PROTOCOL, dict(registered_at='2026-11-17T07:10:00+00:00', frozen_sha256={}))
            save(root, 'context.json', dict(report_directory='context'))
            save(root, 'context/summary.json', dict(finished_at='2026-11-17T07:20:00+00:00'))
            save(root, 'universe.json', eligible)
            save(root, 'benchmark.json', {})
            benchmark = pd.DataFrame(dict(date=['2026-11-17']))
            context = dict(clocks={}, current_universe='universe.json', current_universe_sha256=audit.sha('universe.json'))
            stack.enter_context(patch.object(audit.forward, 'load_profile', return_value=(spec, registry)))
            stack.enter_context(patch.object(audit.forward, 'paths', return_value=(directory, public, root / profile_path)))
            stack.enter_context(patch.object(audit.forward, 'current_context', return_value=(eligible, benchmark, context)))
            stack.enter_context(patch.object(audit, 'bound_context', return_value=(benchmark, context,
                dict(file='benchmark.json', sha256=audit.sha('benchmark.json')), {})))
            save(root, 'reports/cohort/sources.json', [record]); save(root, 'reports/cohort/feature_exclusions.json', [])
            panel.to_parquet(directory / 'features.parquet', index=False)
            common = dict(file='data/cohort/features.parquet', sha256=audit.sha(directory / 'features.parquet'))
            signal = dict(phase=audit.forward.PHASE, signal_date=spec['day'], protocol=profile_path,
                protocol_sha256=audit.sha(profile_path), registry_sha256=audit.sha(audit.forward.REGISTRY), registration_commit='HEAD',
                generated_at='2026-11-17T08:00:00+00:00', requested=1, source_complete=True, candidates=1,
                common_input=common, benchmark_sessions=[spec['day']], quote_clocks={}, feature_exclusion_counts={},
                sources_file='reports/cohort/sources.json', sources_sha256=audit.sha('reports/cohort/sources.json'),
                current_universe='universe.json', current_universe_sha256=audit.sha('universe.json'), rankings={},
                new_http_requests=3, top_k=20, new_training_runs=0, new_account_replays=0, model_promoted=False,
                qualified_win_rate=None, whole_history_net_metrics=None,
                target_windows=[dict(horizon_sessions=h, status='WAIT_FUTURE_SESSIONS', entry_date=None,
                                     exit_date=None, future_sessions_observed=0) for h in (1,3,5)])
            rankings = audit.ranked(panel, bundles(), SPEC['original_features'], SPEC['candidate_features'])
            for name, frame in rankings.items():
                target = public / (name + '_ranking.csv'); frame.to_csv(target, index=False)
                frame.head(20).to_csv(public / (name + '_top20.csv'), index=False)
                signal['rankings'][name] = dict(file=str(target.relative_to(root)), sha256=audit.sha(target),
                    common_input_sha256=common['sha256'], model_sha256=registry['frozen_sha256'][model_paths[name]])
            save(root, spec['signal'], signal)
            result = audit.verify(profile_path); receipt = json.loads(result.read_text())
            self.assertEqual(receipt['raw_live_pairs_reconstructed'], 1)
            self.assertEqual(receipt['capture_http_requests'], 3)
            self.assertEqual(receipt['feature_rows'], 1)
            self.assertEqual(gate.validated_audit(profile_path)['signal_sha256'], audit.sha(spec['signal']))
            (directory / 'features.parquet').write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'Changed audited signal evidence'):
                gate.validated_audit(profile_path)


if __name__ == '__main__': unittest.main()
