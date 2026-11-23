"""New observation/evaluation tests; fixtures are synthetic, with no market I/O."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

import asr_quote_eval_v81 as q
from asr_akshare_router_live import DataRouter
from asr_akshare_router_v79 import bounded_wait


SESSIONS = ['2026-11-17','2026-11-18','2026-11-19','2026-11-20','2026-11-23','2026-11-24','2026-11-25']
SIGNAL = dict(signal_date=SESSIONS[0],generated_at='2026-11-17T20:00:00+08:00')


def bars():
    return pd.DataFrame(dict(date=SESSIONS,open=[100.,100.,110.,120.,130.,140.,150.],
                             raw_open=[10.,10.,10.5,11.,11.5,12.,12.5],volume=[100.]*7))


def target(value):
    return dict(canonical_open_return=value,raw_open_return=value)


def rankings():
    return {name:pd.DataFrame(dict(symbol=symbols,score=[4.,3.,2.,1.])) for name,symbols in
            [('asr',['a','b','c','d']),('ridge',['b','c','a','d']),('asr_ranker_v58',['c','a','b','d'])]}


class QuoteWindowTests(unittest.TestCase):
    def test_hand_calculated_exact_h1_h3_h5_open_returns(self):
        for h,end,canonical,raw in [(1,SESSIONS[2],.1,.05),(3,SESSIONS[4],.3,.15),(5,SESSIONS[6],.5,.25)]:
            with self.subTest(h=h):
                r=q.quote_target(SIGNAL,SESSIONS,bars(),'2026-11-25T20:00:00+08:00',h,{})
                self.assertEqual(r['entry_date'],SESSIONS[1]); self.assertEqual(r['exit_date'],end)
                self.assertAlmostEqual(r['canonical_open_return'],canonical)
                self.assertAlmostEqual(r['raw_open_return'],raw)
                self.assertEqual(r['execution_status'],'UNRESOLVED_NO_EXECUTION_EVIDENCE')

    def test_unobserved_dates_stay_null(self):
        for h in [1,3,5]:
            r=q.quote_target(SIGNAL,SESSIONS[:1],None,'2026-11-17T20:00:00+08:00',h,{})
            self.assertIsNone(r['entry_date']); self.assertIsNone(r['exit_date'])
            self.assertIsNone(r['canonical_open_return'])

    def test_missing_exact_bar_never_rolls_to_nearby_open(self):
        for missing in [SESSIONS[1],SESSIONS[2]]:
            r=q.quote_target(SIGNAL,SESSIONS,bars().loc[lambda b:b.date.ne(missing)],'2026-11-25T20:00:00+08:00',1,{})
            self.assertEqual(r['status'],'UNRESOLVED_EXACT_BAR_MISSING'); self.assertIsNone(r['canonical_open_return'])

    def test_duplicate_unordered_or_future_bars_rejected(self):
        for b in [pd.concat([bars(),bars().iloc[[-1]]]),bars().iloc[::-1],bars().assign(date=SESSIONS[:-1]+['2026-11-26'])]:
            with self.subTest(dates=b.date.tolist()),self.assertRaises(ValueError):
                q.quote_target(SIGNAL,SESSIONS,b,'2026-11-25T20:00:00+08:00',1,{})

    def test_future_or_duplicate_sessions_rejected(self):
        for sessions in [SESSIONS,SESSIONS[:2]+SESSIONS[1:]]:
            with self.subTest(sessions=sessions),self.assertRaises(ValueError):
                q.quote_target(SIGNAL,sessions,None,'2026-11-19T20:00:00+08:00',1,{})

    def test_late_signal_or_exit_before_0930_rejected(self):
        with self.assertRaisesRegex(ValueError,'after entry'):
            q.quote_target(dict(SIGNAL,generated_at='2026-11-18T09:30:00+08:00'),SESSIONS,bars(),'2026-11-25T20:00:00+08:00',1,{})
        with self.assertRaisesRegex(ValueError,'not been observed'):
            q.quote_target(SIGNAL,SESSIONS[:3],bars().iloc[:3],'2026-11-19T09:29:59+08:00',1,{})

    def test_naive_timestamp_and_calendar_regression_rejected(self):
        with self.assertRaises(ValueError):q.stamp('2026-11-17T20:00:00')
        for current in [SESSIONS[:1],SESSIONS[1:],SESSIONS[:2]+[SESSIONS[1]]]:
            with self.assertRaises(ValueError):q.calendar_extension(SESSIONS[:2],current)

    def test_known_st_no_trade_and_locked_quotes_remain_unknown(self):
        for column,value,status in [('isST','1.0','UNRESOLVED_KNOWN_RISK'),('tradestatus','0','UNRESOLVED_KNOWN_NO_QUOTE'),
                                    ('volume',0,'UNRESOLVED_KNOWN_NO_QUOTE'),('limit_locked',True,'UNRESOLVED_KNOWN_LOCKED_LIMIT')]:
            with self.subTest(column=column):
                b=bars();b.loc[1,column]=value
                r=q.quote_target(SIGNAL,SESSIONS,b,'2026-11-25T20:00:00+08:00',1,{})
                self.assertEqual(r['status'],status);self.assertIsNone(r['canonical_open_return'])

    def test_bad_prices_remain_unknown(self):
        for value in [0.,-1.,np.nan,np.inf]:
            b=bars();b.loc[1,'raw_open']=value
            self.assertEqual(q.quote_target(SIGNAL,SESSIONS,b,'2026-11-25T20:00:00+08:00',1,{})['status'],'UNRESOLVED_INVALID_PRICE')

    def test_exit_day_risk_is_not_backfilled_to_entry(self):
        r=q.quote_target(SIGNAL,SESSIONS,bars(),'2026-11-25T20:00:00+08:00',1,{SESSIONS[2]:'RISK_OBSERVED_AT_DAY_CLOSE'})
        self.assertEqual(r['risk_at_entry'],'UNKNOWN');self.assertEqual(r['risk_at_exit'],'RISK_OBSERVED_AT_DAY_CLOSE')
        self.assertIsNone(r['canonical_open_return'])

    def test_later_risk_vintage_cannot_change_earlier_observation(self):
        early=dict(day=SESSIONS[1],observed_at='2026-11-18T20:00:00+08:00',current_universe='early')
        later=dict(day=SESSIONS[2],observed_at='2026-11-19T20:00:00+08:00',current_universe='later')
        rows={'early':[dict(symbol='a',provider_risk_member=False,reason=None)],
              'later':[dict(symbol='a',provider_risk_member=True,reason='PROVIDER_RISK_BOARD')]}
        observations=[(None,early,None),(None,later,None)]
        with patch.object(q,'read',side_effect=lambda p:rows[p]):
            self.assertEqual(q.risk_vintage(observations,early['observed_at']),{SESSIONS[1]:{'a':'DAY_CLOSE_NAME_RISK_SCREEN_ONLY'}})


class MetricsTests(unittest.TestCase):
    def test_union_missing_blocks_all_three_top_aggregates(self):
        targets={s:target(.1) for s in 'abcd'};targets['c']=target(None)
        r=q.quote_metrics(rankings(),targets,1)
        self.assertEqual(r['required_union_count'],3);self.assertFalse(r['paired_top_k_quotes_ready'])
        for model in r['models'].values():
            self.assertIsNone(model['mean_canonical_quote_return']);self.assertIsNone(model['positive_canonical_quote_fraction'])

    def test_hand_calculated_three_model_paired_differences(self):
        r=q.quote_metrics(rankings(),{s:target(v) for s,v in zip('abcd',[.1,-.2,.3,0.])},1)
        self.assertAlmostEqual(r['paired_differences']['asr_minus_ridge'],.3)
        self.assertAlmostEqual(r['paired_differences']['asr_ranker_v58_minus_asr'],.2)
        self.assertEqual(r['models']['ridge']['positive_canonical_quote_fraction'],0.)
        self.assertIsNone(r['qualified_win_rate']);json.dumps(r,allow_nan=False)

    def test_nonselected_missing_does_not_shrink_rank_ic_denominator(self):
        targets={s:target(.1*i) for i,s in enumerate('abcd')};targets['d']=target(None)
        r=q.quote_metrics(rankings(),targets,1)
        self.assertTrue(r['paired_top_k_quotes_ready'])
        self.assertTrue(all(v['all_candidate_rank_ic'] is None for v in r['models'].values()))

    def test_hand_calculated_rank_ic_and_constant_values(self):
        frames=rankings();frames['asr']['score']=[4.,3.,2.,1.]
        targets={s:target(v) for s,v in zip('abcd',[.4,.3,.2,.1])}
        self.assertAlmostEqual(q.quote_metrics(frames,targets,1)['models']['asr']['all_candidate_rank_ic'],1.)
        frames['asr']['score']=1.
        self.assertIsNone(q.quote_metrics(frames,targets,1)['models']['asr']['all_candidate_rank_ic'])
        self.assertTrue(all(r['all_candidate_rank_ic'] is None for r in q.quote_metrics(rankings(),{s:target(.1) for s in 'abcd'},1)['models'].values()))

    def test_unpaired_nonfinite_or_dropped_targets_rejected(self):
        for changed in [dict(canonical_open_return=.1,raw_open_return=None),target(np.inf)]:
            targets={s:target(.1) for s in 'abcd'};targets['a']=changed
            with self.assertRaises(ValueError):q.quote_metrics(rankings(),targets,1)
        with self.assertRaises(ValueError):q.quote_metrics(rankings(),{s:target(.1) for s in 'abc'},1)


class CollectionTests(unittest.TestCase):
    def test_same_date_cache_has_zero_http_and_keeps_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);p=directory/'bars.parquet';bars().to_parquet(p,index=False)
            cache={'old_st_identity':dict(symbol='old_st_identity',ok=True,bars=str(p),bars_sha256=q.sha(p))}
            factory=Mock(side_effect=AssertionError('no network'))
            rows,used=q.collect_originals(['old_st_identity','missing_identity'],cache,directory,SESSIONS[-1],0,client_factory=factory)
            self.assertEqual([r['symbol'] for r in rows],['old_st_identity','missing_identity'])
            self.assertTrue(rows[0]['ok']);self.assertFalse(rows[1]['ok']);self.assertEqual(used,0);factory.assert_not_called()

    def test_future_cache_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'bars.parquet';bars().to_parquet(p,index=False)
            cache={'a':dict(symbol='a',ok=True,bars=str(p),bars_sha256=q.sha(p))}
            with self.assertRaises(ValueError):q.collect_originals(['a'],cache,Path(tmp),SESSIONS[0],0)

    def test_live_receipts_budget_and_single_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp)
            def fetch(symbol,*_):
                for path in [directory/'live/vendor'/symbol/'akshare_eastmoney/http/0/request.json',
                             directory/'live/factors'/symbol/'http/0/request.json']:
                    path.parent.mkdir(parents=True);path.write_text('{}')
                return dict(symbol=symbol,ok=False)
            client=Mock();client.fetch.side_effect=fetch;factory=Mock(return_value=client)
            rows,used=q.collect_originals(['a','b','c'],{},directory,SESSIONS[0],9,client_factory=factory)
            self.assertEqual(used,4);self.assertEqual(client.fetch.call_count,2);factory.assert_called_once()
            self.assertEqual(rows[2]['reason'],'NO_RESERVED_REQUEST_BUDGET')

    def test_three_failures_preserve_remaining_unknown_identities(self):
        with tempfile.TemporaryDirectory() as tmp:
            client=Mock();client.fetch.side_effect=lambda s,*_:dict(symbol=s,ok=False)
            rows,used=q.collect_originals(list('abcdef'),{},Path(tmp),SESSIONS[0],42,client_factory=Mock(return_value=client))
            self.assertEqual(client.fetch.call_count,3);self.assertEqual(len(rows),6)
            self.assertEqual(rows[-1]['reason'],'NOT_ATTEMPTED_AFTER_THREE_FAILURES')

    def test_changed_bar_fingerprint_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'changed';p.write_text('changed')
            with self.assertRaises(ValueError):
                q.collect_originals(['a'],{'a':dict(symbol='a',ok=True,bars=str(p),bars_sha256='bad')},Path(tmp),SESSIONS[0],0)

    def test_timeout_immediately_falls_back_and_circuit_skips_dead_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'valid';p.write_bytes(b'source fixture')
            calls=[]
            def worker(directory,provider,symbol,*_):
                calls.append((symbol,provider))
                if provider=='akshare_eastmoney':
                    return dict(provider=provider,ok=False,category='UNAVAILABLE',error_type='HARD_DEADLINE')
                return dict(provider=provider,ok=True,bars=str(p),bars_sha256=q.sha(p))
            with patch('asr_akshare_router_live.run_provider',side_effect=worker):
                router=DataRouter(Path(tmp)/'router')
                for symbol in ['sh600000','sz000001']:
                    selected,receipt=router.fetch(symbol,'2025-01-01','2026-11-17')
                    self.assertEqual(selected['provider'],'akshare_sina');self.assertTrue(receipt['ok'])
            self.assertEqual(calls,[('sh600000','akshare_eastmoney'),('sh600000','akshare_sina'),('sz000001','akshare_sina')])

    def test_hard_deadline_reaps_a_real_hung_child(self):
        child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
        start=time.monotonic()
        try:
            self.assertFalse(bounded_wait(child,.05));self.assertIsNotNone(child.poll())
            self.assertLess(time.monotonic()-start,2.)
        finally:
            if child.poll() is None:child.kill();child.wait()


class ObservationBindingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        fixed_clock=Mock(wraps=datetime);fixed_clock.now.return_value=datetime(2026,11,26,tzinfo=timezone.utc)
        self.patches=[patch.object(q,'ROOT',self.root),patch('asr_forward_akshare_v80.ROOT',self.root),
                      patch.object(q,'committed'),patch.object(q,'datetime',fixed_clock)]
        for p in self.patches:p.start()
        self.profile_path='profile.json';self.profile=dict(signal='signal.json');self.signal=dict(SIGNAL,benchmark_sessions=SESSIONS[:1])
        for p in ['profile.json','signal.json']:(self.root/p).write_text('{}')
        directory,public,canonical=q.observation_paths(SESSIONS[0]);directory.mkdir(parents=True);public.mkdir(parents=True);canonical.parent.mkdir(parents=True)
        self.contract=dict(phase='v81-date-bound-original-candidate-quote-observation',day=SESSIONS[0],profile=self.profile_path,
                           profile_sha256=q.sha(self.root/self.profile_path),requested=2,prepared_at='2026-11-17T19:00:00+08:00',
                           frozen_sha256={},source_capture=None,maximum_http_requests=0)
        q.write_json(canonical,self.contract)
        sources=[dict(symbol=s,ok=False,reason='NO_RESERVED_REQUEST_BUDGET') for s in ['a','b']]
        q.write_json(public/'sources.json',sources)
        self.audit=dict(current_universe='audited_universe.json',current_universe_sha256='audited_hash')
        self.bench=dict(file='audited_benchmark.parquet',sha256='benchmark_hash')
        self.obs=dict(phase='v81-original-candidate-quote-observation',day=SESSIONS[0],profile=self.profile_path,
                      profile_sha256=q.sha(self.root/self.profile_path),signal=self.profile['signal'],signal_sha256=q.sha(self.root/'signal.json'),
                      contract=str(canonical.relative_to(self.root)),contract_sha256=q.sha(canonical),requested=2,requested_symbols=['a','b'],
                      observed_at='2026-11-17T20:00:00+08:00',benchmark=self.bench,sessions=SESSIONS[:1],
                      current_universe=self.audit['current_universe'],current_universe_sha256=self.audit['current_universe_sha256'],
                      sources_file=str((public/'sources.json').relative_to(self.root)),sources_sha256=q.sha(public/'sources.json'),
                      known_sources=0,unknown_sources=2,new_http_requests=0,evidence_sha256={})
        self.path=public/'observation.json'

    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.tmp.cleanup()

    def validate(self):
        self.path.write_text(json.dumps(self.obs))
        with patch.object(q,'bound_context',return_value=(pd.DataFrame(dict(date=SESSIONS[:1])),self.audit,self.bench,{})):
            return q.validated_observation(self.path,self.profile_path,self.profile,self.signal,['a','b'])

    def test_consistent_unknown_observation_is_accepted(self):
        self.assertEqual(len(self.validate()[1]),2)

    def test_self_consistent_swapped_benchmark_or_risk_universe_rejected(self):
        for change in [dict(benchmark=dict(file='other',sha256='self_reported_hash')),dict(current_universe='other',current_universe_sha256='self_reported_hash')]:
            old=deepcopy(self.obs);self.obs.update(change)
            with self.assertRaisesRegex(ValueError,'context audit'):self.validate()
            self.obs=old

    def test_phase_profile_and_known_unknown_counts_are_not_self_certified(self):
        for change in [dict(phase='other'),dict(profile='other'),dict(known_sources=1),dict(requested=1),dict(requested_symbols=['a'])]:
            old=deepcopy(self.obs);self.obs.update(change)
            with self.assertRaises(ValueError):self.validate()
            self.obs=old

    def test_unmanifested_raw_response_is_rejected(self):
        directory,_,_=q.observation_paths(SESSIONS[0]);(directory/'response.bin').write_bytes(b'new raw response')
        with self.assertRaisesRegex(ValueError,'manifest'):self.validate()

    def test_future_observation_is_rejected(self):
        q.datetime.now.return_value=datetime(2026,11,17,10,tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError,'Future'):self.validate()

    def test_prior_day_capture_cannot_replace_live_observation(self):
        contract=dict(self.contract,source_capture='capture.json',frozen_sha256={'capture.json':'unused'})
        with patch.object(q,'checked'),patch.object(q,'read',return_value=dict(signal_date='2026-11-16',phase='same',source_complete=True)):
            with self.assertRaisesRegex(ValueError,'same-day'):q.cache_sources(contract,dict(phase='same'))


class ActualContextBindingTests(unittest.TestCase):
    def test_preserved_raw_context_manifest_uses_its_data_directory(self):
        protocol='research/asr_v80_current_context.json'
        context=q.read(protocol);public=Path(context['report_directory'])
        audit=q.read(public/'context_audit.json')
        inputs=[protocol,str(public/'summary.json'),str(public/'context_audit.json'),audit['current_universe']]
        contract=dict(context_protocol=protocol,day=context['day'],frozen_sha256={p:q.sha(q.ROOT/p) for p in inputs})
        benchmark,_,_,evidence=q.bound_context(contract)
        self.assertEqual(benchmark.date.iloc[-1],context['day'])
        self.assertTrue(evidence);self.assertTrue(all(p.startswith(context['data_directory']+'/') for p in evidence))


if __name__ == '__main__':
    unittest.main()
