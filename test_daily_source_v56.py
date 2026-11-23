"""Synthetic transport/date fixtures only; no live network or market-performance labels."""
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import baostock
import numpy as np
import pandas as pd

import asr_daily_source_v56 as d

REAL_ROOT=d.ROOT
DAY='2026-11-16'  # Synthetic future clock; never a saved market observation.
CLOCK=datetime(2026,11,16,8,tzinfo=timezone.utc)
PILOTS=['sh600000','sz000001','sh603486','sz002385']


def profile():
    return dict(phase='v56-daily-fixed-cohort-source-profile',max_runs_per_date=2,minimum_recheck_seconds=1800,
        budget_roots=['reports_v3/asr_v54','reports_v3/asr_daily_v56'],pilot_symbols=PILOTS,
        history_start='2025-01-01',minimum_query_gap_seconds=0,consecutive_failure_stop=3,top_k=20,
        blocked_http_hosts=['web.ifzq.gtimg.cn'],universe='universe.json',expected_requested=6,
        models={name:dict(file=str(REAL_ROOT/path)) for name,path in {
            'asr':'data_research/time_extension_v4/results/models/lightgbm_full66_h5_2026-07-01.joblib',
            'ridge':'data_research/time_extension_v4/results/models/linear_full66_h5_2026-07-01.joblib'}.items()})


def bars(symbol,flag,last=DAY):
    dates=pd.bdate_range(end=last,periods=320);i=np.arange(len(dates))
    price=10+.002*i+.08*np.sin(i/11+int(symbol[-1]))
    multiplier=10 if flag=='1' else 1
    return pd.DataFrame(dict(date=dates.strftime('%Y-%m-%d'),code=symbol[:2]+'.'+symbol[2:],
        open=price*multiplier,high=(price+.1)*multiplier,low=(price-.1)*multiplier,
        close=(price+.01)*multiplier,volume=10000000+i*100,amount=100000000+i*1000,
        tradestatus='1',isST='0')).astype(str)


class DailySourceTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.tmp=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(d,'ROOT',self.tmp))
        self.stack.enter_context(patch.object(d,'now',return_value=CLOCK))
        self.stack.enter_context(patch.object(d.socket,'setdefaulttimeout'))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        self.bs=baostock
        self.stack.enter_context(patch.object(self.bs,'login',return_value=SimpleNamespace(error_code='0',error_msg='success')))
        self.stack.enter_context(patch.object(self.bs,'logout'))
        clock='20261116150000';parts=['']*31;parts[30]=clock
        response=SimpleNamespace(content=('v_sh000300="'+'~'.join(parts)+'";v_sz000001="'+'~'.join(parts)+'";').encode('gbk'))
        self.http=Mock();self.http.return_value.get.return_value=response
        self.stack.enter_context(patch.object(d,'GuardedHTTP',self.http))
        self.stack.enter_context(patch.object(d.subprocess,'check_output',return_value=b'frozen-contract-commit'))
        self.rows=PILOTS+['sh600001','sz000002']
        (self.tmp/'universe.json').write_text(json.dumps([dict(symbol=s,reason=None) for s in self.rows]))
        self.contract=dict(profile(),phase=d.PHASE,signal_date=DAY,universe_scope='FIXED_TEST_COHORT')
        self.path=self.tmp/'contract.json';self.path.write_text(json.dumps(self.contract))
        self.query=Mock(side_effect=self.fake_query)
        self.stack.enter_context(patch.object(d,'query',self.query))

    def fake_query(self,bs,symbol,flag,start,end,path):
        result=bars(symbol,flag)
        d.write_json(path,dict(fields=result.columns.tolist(),rows=result.values.tolist()))
        return result

    def prior(self,version='asr_v54',name='run1',finished=None,**extra):
        directory=self.tmp/'reports_v3'/version/DAY/name;directory.mkdir(parents=True)
        payload=dict(signal_date=DAY,finished_at=(finished or CLOCK-timedelta(hours=1)).isoformat(),
            full_pool_capture_complete=False,rankings_generated=False,**extra)
        d.write_json(directory/'capture.json',payload)
        return directory

    def capture(self):return d.capture_locked(self.path,self.contract)

    def test_legacy_and_new_attempts_share_one_budget(self):
        self.prior();self.prior('asr_daily_v56','run2')
        state=d.daily_state(DAY,self.contract,CLOCK)
        self.assertEqual((state['attempts_used'],state['attempts_remaining']),(2,0))
        with self.assertRaisesRegex(ValueError,'Shared daily source budget exhausted'):self.capture()
        self.http.assert_not_called();self.bs.login.assert_not_called()

    def test_recheck_uses_prior_terminal_time_and_exact_interval(self):
        self.prior(finished=CLOCK-timedelta(seconds=1799))
        with self.assertRaisesRegex(ValueError,'too early'):d.require_budget(DAY,self.contract,CLOCK)
        self.assertTrue(d.require_budget(DAY,self.contract,CLOCK+timedelta(seconds=1))['ready'])

    def test_unfinished_run_needs_investigation_not_an_automatic_retry(self):
        (self.tmp/'reports_v3/asr_daily_v56'/DAY/'unfinished').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,'Unfinished prior run'):self.capture()
        self.http.assert_not_called()

    def test_completed_signal_and_wrong_prior_clocks_are_rejected(self):
        directory=self.prior();payload=json.loads((directory/'capture.json').read_text())
        payload['full_pool_capture_complete']=payload['rankings_generated']=True
        (directory/'capture.json').write_text(json.dumps(payload))
        with self.assertRaises(FileExistsError):d.daily_state(DAY,self.contract,CLOCK)
        payload['rankings_generated']=False;payload['finished_at']=(CLOCK+timedelta(seconds=6)).isoformat()
        (directory/'capture.json').write_text(json.dumps(payload))
        with self.assertRaisesRegex(ValueError,'clock'):d.daily_state(DAY,self.contract,CLOCK)

    def test_next_date_has_a_distinct_budget_without_touching_old_date(self):
        self.prior();self.prior('asr_daily_v56','run2')
        state=d.daily_state('2026-11-17',self.contract,CLOCK+timedelta(days=1))
        self.assertEqual((state['attempts_used'],state['attempts_remaining']),(0,2))
        self.assertEqual(len(list((self.tmp/'reports_v3').rglob('capture.json'))),2)

    def test_backfill_and_future_preparation_fail_before_profile_or_network(self):
        with patch.object(d,'load_profile') as loader:
            for day in ['2026-11-13','2026-11-17']:
                with self.assertRaises(ValueError):d.prepare(day)
            loader.assert_not_called()
        self.http.assert_not_called()

    def test_prepare_is_exclusive_and_preserves_daily_profile(self):
        (self.tmp/d.PROFILE).parent.mkdir(parents=True)
        (self.tmp/d.PROFILE).write_text('{}')
        with patch.object(d,'load_profile',return_value=(profile(),'profile-commit')):
            path=d.prepare(DAY);saved=json.loads(path.read_text())
            self.assertEqual(saved['max_runs_per_date'],2)
            self.assertFalse(saved['full_current_exchange_universe'])
            with self.assertRaises(FileExistsError):d.prepare(DAY)
            self.assertEqual(json.loads(path.read_text()),saved)

    def test_contract_requires_commit_and_unchanged_profile_rules(self):
        (self.tmp/d.PROFILE).parent.mkdir(parents=True);(self.tmp/d.PROFILE).write_text('{}')
        with patch.object(d,'load_profile',return_value=(profile(),'profile-commit')):
            path=d.prepare(DAY)
            with patch.object(d,'committed',side_effect=ValueError('not committed')):
                with self.assertRaisesRegex(ValueError,'not committed'):d.load_contract(path)
            with patch.object(d,'committed'):
                self.assertEqual(d.load_contract(path)['signal_date'],DAY)
                payload=json.loads(path.read_text());payload['max_runs_per_date']=3;path.write_text(json.dumps(payload))
                with self.assertRaisesRegex(ValueError,'changed frozen profile'):d.load_contract(path)

    def test_process_lock_blocks_simultaneous_capture_and_releases(self):
        with d.day_lock(DAY):
            with self.assertRaisesRegex(RuntimeError,'process lock'):
                with d.day_lock(DAY):pass
        with d.day_lock(DAY):pass

    def test_serial_gap_applies_between_all_history_queries(self):
        contract=dict(self.contract,minimum_query_gap_seconds=.25)
        history=d.SerialHistory(self.bs,contract)
        with patch.object(d,'query'),patch.object(d.time,'monotonic',side_effect=[100,100.1,100.4]),patch.object(d.time,'sleep') as pause:
            history.fetch('sh000300','3',self.tmp/'a');history.fetch(PILOTS[0],'3',self.tmp/'b')
            self.assertEqual(history.calls,2);self.assertAlmostEqual(pause.call_args.args[0],.15)

    def test_login_failure_retains_all_unattempted_with_no_history(self):
        self.bs.login.return_value=SimpleNamespace(error_code='10002007',error_msg='fixture network failure')
        result=self.capture()
        self.assertEqual((result['query_calls'],result['attempted_symbols'],result['unattempted_symbols']),(0,0,6))
        self.query.assert_not_called();self.bs.logout.assert_not_called()
        outcomes=json.loads(next((self.tmp/'reports_v3/asr_daily_v56').rglob('outcomes.json')).read_text())
        self.assertTrue(all(not r['attempted'] and not r['ok'] for r in outcomes))
        self.assertEqual(result['source_failed'],0)

    def test_stale_benchmark_stops_before_pilots_or_scoring(self):
        def stale(bs,symbol,flag,start,end,path):
            result=bars(symbol,flag,'2026-11-13');d.write_json(path,dict(rows=result.values.tolist()));return result
        self.query.side_effect=stale
        with patch.object(d,'score_same_input') as scorer:
            result=self.capture();scorer.assert_not_called()
        self.assertEqual(result['query_calls'],1);self.assertEqual(result['attempted_symbols'],0)
        self.assertFalse(result['preflight_ready']);self.bs.logout.assert_called_once()

    def test_failed_pilot_prevents_full_collection(self):
        def pilot_error(bs,symbol,flag,start,end,path):
            if symbol==PILOTS[1]:raise TimeoutError('fixture pilot failure')
            return self.fake_query(bs,symbol,flag,start,end,path)
        self.query.side_effect=pilot_error
        with patch.object(d,'score_same_input') as scorer:
            result=self.capture();scorer.assert_not_called()
        self.assertEqual((result['attempted_symbols'],result['source_failed'],result['unattempted_symbols']),(4,1,2))
        self.assertFalse(result['preflight_ready'])

    def test_three_consecutive_full_collection_failures_preserve_tail_unattempted(self):
        rows=PILOTS+['sh600001','sz000002','sh600002','sz000003']
        (self.tmp/'universe.json').write_text(json.dumps([dict(symbol=s,reason=None) for s in rows]))
        self.contract['expected_requested']=8
        def fail(bs,symbol,flag,start,end,path):
            if symbol in rows[4:7]:raise TimeoutError('fixture source stop')
            return self.fake_query(bs,symbol,flag,start,end,path)
        self.query.side_effect=fail
        result=self.capture()
        self.assertEqual((result['attempted_symbols'],result['source_failed'],result['unattempted_symbols']),(7,3,1))
        self.assertEqual(result['query_calls'],12);self.assertFalse(result['rankings_generated'])

    def test_complete_synthetic_capture_scores_real_frozen_models_on_identical_features(self):
        result=self.capture()
        self.assertTrue(result['full_pool_capture_complete'] and result['rankings_generated'])
        self.assertEqual((result['query_calls'],result['attempted_symbols'],result['feature_eligible']),(13,6,6))
        matrix=pd.read_parquet(self.tmp/result['common_input']['file'])
        self.assertEqual(len(matrix),6)
        expected=set(matrix.symbol)
        for name,row in result['rankings'].items():
            frame=pd.read_csv(self.tmp/row['file'])
            self.assertEqual(set(frame.symbol),expected)
            self.assertEqual(row['common_input_sha256'],result['common_input']['sha256'])
        self.assertEqual(set(result['rankings']),{'asr','ridge'})
        self.assertEqual(len(list((self.tmp/'reports_v3/asr_daily_v56'/DAY).glob('complete_signal.json'))),1)
        with self.assertRaises(FileExistsError):self.capture()
        self.assertIsNone(result['qualified_win_rate'])

    def test_current_st_is_excluded_from_scoring_but_not_source_coverage(self):
        def risk(bs,symbol,flag,start,end,path):
            frame=self.fake_query(bs,symbol,flag,start,end,path)
            if symbol==PILOTS[0]:frame.loc[frame.index[-1],'isST']='1'
            return frame
        self.query.side_effect=risk
        result=self.capture()
        self.assertTrue(result['full_pool_capture_complete']);self.assertEqual(result['feature_eligible'],5)
        frame=pd.read_csv(self.tmp/result['rankings']['asr']['file'])
        self.assertNotIn(PILOTS[0],frame.symbol.tolist())

    def test_midnight_before_scoring_never_creates_a_completed_signal(self):
        original=d.score_same_input
        def cross_day(matrix,bundles):
            result=original(matrix,bundles);d.now.return_value=CLOCK+timedelta(days=1);return result
        with patch.object(d,'score_same_input',side_effect=cross_day):result=self.capture()
        self.assertTrue(result['full_pool_capture_complete']);self.assertFalse(result['rankings_generated'])
        self.assertIn('Only today',result['failure'])
        self.assertFalse(list((self.tmp/'reports_v3/asr_daily_v56'/DAY).glob('complete_signal.json')))


if __name__=='__main__':unittest.main()
