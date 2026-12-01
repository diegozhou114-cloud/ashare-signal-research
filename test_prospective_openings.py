import json
import subprocess
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

import pandas as pd

from research.audit_public_paper_ledger import audit_scenario
from research import collect_parallel_openings as parallel
from research import run_prospective_sessions as session_runner
from research.collect_prospective_ex_dates import inspect_page
from research.paper_replay_verified_h3 import simulate
from research.prospective_net_account_progress import summarize
from research.run_prospective_openings import due_windows


class ProspectiveOpeningTests(unittest.TestCase):
    def test_consecutive_sessions_route_only_due_openings_to_capture(self):
        protocol = 'protocol.json'
        day = '2026-12-04'
        with (TemporaryDirectory() as work,
              patch.object(session_runner, 'wait_for_session_clock') as wait,
              patch.object(session_runner, 'path', side_effect=lambda p: Path(work) / p),
              patch.object(session_runner.openings, 'plan', return_value={'cohorts': [{'hold_sessions': 1}]}) as plan,
              patch.object(session_runner, 'collect_with_retry') as collect,
              patch.object(session_runner, 'collect_close') as close,
              patch.object(session_runner.openings, 'finish') as finish):
            session_runner.run_session(protocol, day)
            plan.assert_called_once_with(protocol, '2026-12-03', day)
            collect.assert_called_once_with(protocol, day)
            close.assert_called_once_with(day)
            finish.assert_called_once_with(protocol, day)
            self.assertEqual([(t.hour, t.minute) for _, t in (c.args for c in wait.call_args_list)],
                             [(9, 32), (15, 10)])
            collect.reset_mock()
            plan.return_value = {'cohorts': []}
            session_runner.run_session(protocol, day)
            collect.assert_not_called()
            self.assertEqual(close.call_count, 2)
            self.assertEqual(finish.call_count, 2)

    def test_model_win_rates_use_common_cohorts_and_bound_missing_outcomes(self):
        sessions = pd.bdate_range('2026-11-25', periods=10).strftime('%Y-%m-%d').tolist()
        settings = dict(
            fixed_first_signal_date=sessions[0], independent_cohort_spacing_benchmark_sessions=5,
            initial_cash_cny=200000, minimum_observed_benchmark_sessions=120,
            comparison={'primary_contrast': ['candidate', 'asr']},
            primary_hold_sessions=5, secondary_hold_sessions=[1, 3],
            models=['asr', 'ridge', 'ranker', 'candidate'])
        complete = dict(net_pnl_cny=dict(asr='2000', ridge='0', ranker='-1000', candidate='3000'),
                        unresolved=dict.fromkeys(settings['models'], 0))
        pending = dict(net_pnl_cny=dict(asr='2000', ridge=None, ranker='4000', candidate='5000'),
                       unresolved=dict(asr=0, ridge=1, ranker=0, candidate=0))
        result = summarize(settings, sessions, {(sessions[0], 1): complete, (sessions[5], 1): pending})
        h1 = result['horizons']['1']['paired_model_metrics']
        self.assertEqual(h1['asr'], dict(settled_cohorts=1, positive_cohorts=1, positive_frequency=1.0,
                                        mean_net_return=0.01, mature_known_cohorts=2, mature_positive_frequency_bounds=[1.0, 1.0]))
        self.assertEqual(h1['ridge']['positive_cohorts'], 0)
        self.assertEqual(h1['ridge']['mature_positive_frequency_bounds'], [0.0, 0.5])
        self.assertEqual(h1['ranker']['mean_net_return'], -0.005)
        immature = summarize(settings, sessions[:2], {})['horizons']['5']['paired_model_metrics']['asr']
        self.assertEqual(immature, dict(settled_cohorts=0, positive_cohorts=0, positive_frequency=None,
                                        mean_net_return=None, mature_known_cohorts=0, mature_positive_frequency_bounds=None))
        self.assertIsNone(result['qualified_win_rate'])

    def test_retry_waits_for_the_afternoon_and_keeps_the_registered_session(self):
        day = '2026-12-01'
        now = datetime(2026, 12, 1, 11, 29, tzinfo=parallel.LOCAL)
        failure = parallel.OpeningSourcesUnavailable(day, {'Tencent': 'incomplete capture'}, True)

        def advance(seconds):
            nonlocal now
            now += timedelta(seconds=seconds)

        with (patch.object(parallel, 'collect', side_effect=[failure, None]) as collect,
              patch.object(parallel, 'datetime', wraps=datetime) as clock,
              patch.object(parallel, 'sleep', side_effect=advance) as delay):
            clock.now.side_effect = lambda zone: now
            parallel.collect_with_retry('protocol.json', day)
        self.assertEqual(now.isoformat(), '2026-12-01T13:01:00+08:00')
        self.assertEqual(collect.call_count, 2)
        self.assertTrue(all(args == ('protocol.json', day) for args, _ in collect.call_args_list))
        self.assertTrue(all(args[0] <= 30 for args, _ in delay.call_args_list))

    def test_retry_surfaces_access_restrictions_and_respects_the_session_cutoff(self):
        day = '2026-12-01'
        for hour, minute, retryable in ((9, 50, False), (14, 49, True)):
            failure = parallel.OpeningSourcesUnavailable(day, {'Sina': 'incomplete capture'}, retryable)
            with (patch.object(parallel, 'collect', side_effect=failure) as collect,
                  patch.object(parallel, 'datetime') as clock, patch.object(parallel, 'sleep') as delay):
                clock.now.return_value = datetime(2026, 12, 1, hour, minute, tzinfo=parallel.LOCAL)
                with self.assertRaises(parallel.OpeningSourcesUnavailable):
                    parallel.collect_with_retry('protocol.json', day)
            collect.assert_called_once_with('protocol.json', day)
            delay.assert_not_called()

    def test_transport_retry_rejects_a_batch_with_an_access_restriction(self):
        with TemporaryDirectory() as tmp:
            receipt = Path(tmp) / 'result.json'
            bad_batches = [{'error': 'requests ConnectionError caused by NameResolutionError'}]
            with (patch.object(parallel, 'path', side_effect=Path),
                  patch.object(parallel, 'read', side_effect=lambda file: json.loads(Path(file).read_text()))):
                receipt.write_text(json.dumps({'bad_batches': bad_batches}))
                self.assertTrue(parallel.transient_failures(str(receipt), 'Tencent', 'incomplete capture'))
                bad_batches.append({'error': 'ACCESS_RESTRICTED: HTTP 403'})
                receipt.write_text(json.dumps({'bad_batches': bad_batches}))
                self.assertFalse(parallel.transient_failures(str(receipt), 'Tencent', 'incomplete capture'))

    def test_parallel_capture_keeps_sina_through_a_tencent_timeout(self):
        day = '2026-11-27'
        plan = dict(cohorts=[dict(signal='signal.json', hold_sessions=1)], previous_audit='close.json',
                    prior_inventory='inventory.json', prior_manifest='manifest.json', prior_capture_contract='capture.json')
        started = Barrier(2, timeout=2)
        calls = []
        contracts = {}
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def resolve(value):
                return root / value

            def read(value):
                return json.loads(resolve(value).read_text())

            def register(file, settings, *_):
                contracts[file] = settings

            def download(command, **kwargs):
                module, destination = command[2:4]
                calls.append(module)
                if len(calls) <= 2:
                    started.wait()
                if module.endswith('tencent_openings'):
                    folder = resolve(contracts[destination]['data_directory'])
                    folder.mkdir(parents=True)
                    if len(contracts) == 1:
                        raise subprocess.TimeoutExpired(command, kwargs['timeout'])
                    result = dict(day=day, active_benchmark=True, bad_batches=[])
                else:
                    folder = resolve(destination) / 'sina'
                    folder.mkdir(parents=True)
                    result = dict(day=day, ok=True)
                (folder/'result.json').write_text(json.dumps(result))

            with (patch.object(parallel, 'path', resolve), patch.object(parallel, 'read', read),
                  patch.object(parallel.openings, 'path', resolve), patch.object(parallel.openings, 'read', read),
                  patch.object(parallel, 'datetime') as clock, patch.object(parallel, 'previous_session'),
                  patch.object(parallel.openings, 'plan', return_value=plan),
                  patch.object(parallel.openings, 'register_once', side_effect=register),
                  patch.object(parallel.openings, 'collect') as audit,
                  patch.object(parallel.subprocess, 'run', side_effect=download)):
                clock.now.return_value = datetime(2026, 11, 27, 9, 40, tzinfo=parallel.LOCAL)
                with self.assertRaisesRegex(RuntimeError, 'Tencent.*TimeoutExpired'):
                    parallel.collect('protocol.json', day)
                audit.assert_not_called()
                self.assertEqual(len(calls), 2)
                parallel.collect('protocol.json', day)
                self.assertEqual(len(calls), 3)
                self.assertEqual(calls[-1], 'research.collect_public_tencent_openings')
                self.assertTrue(any(file.endswith('opening_2.json') for file in contracts))
                audit.assert_called_once_with('protocol.json', day)

    def test_missing_reference_after_prior_halt_keeps_position_at_audited_close(self):
        signal, entry, previous, exit_day = '2026-11-25','2026-11-26','2026-11-30','2026-12-01'
        dates = pd.DatetimeIndex([signal,entry,previous,exit_day])
        picks = [f'sh600{i:03d}' for i in range(20)]
        symbol = picks[0]
        prices = pd.DataFrame(dict(raw_open=[10,10,float('nan'),11], raw_close=[10,10,float('nan'),11],
                                   open=[10,10,float('nan'),11], close=[10,10,float('nan'),11],
                                   amount=[100000,100000,float('nan'),100000], is_suspended=False,
                                   is_st=False,candidate_interval=True),index=dates)
        frames = dict.fromkeys(picks,pd.DataFrame({'is_suspended':[True]},index=dates[1:2]))
        frames[symbol] = prices
        result = simulate(picks,frames,dict.fromkeys(picks,False),dates,10)
        self.assertEqual(result['unresolved'],[dict(symbol=symbol,shares=100,reason='MISSING_ADJUSTED_GAP')])
        result['unresolved_close_mark_cny'] = '1100.00'
        audited = audit_scenario(result,entry,exit_day,signal,previous,lambda s:frames[s].set_axis(
            frames[s].index.strftime('%Y-%m-%d')),Decimal(200000),prior_suspensions={symbol})
        self.assertEqual(audited['pending'],1)

    def test_entry_halt_keeps_the_rejected_order_in_the_full_basket(self):
        dates = pd.DatetimeIndex(['2026-11-25','2026-11-26','2026-11-26','2026-11-27'])
        picks = [f'sh600{i:03d}' for i in range(20)]
        halted = pd.DataFrame({'is_suspended':[True]},index=dates[1:2])
        frames = dict.fromkeys(picks, halted)
        result = simulate(picks,frames,dict.fromkeys(picks,False),dates,10)
        self.assertEqual(len(result['orders']),20)
        self.assertEqual(result['net_pnl_cny'],'0')
        audited = audit_scenario(result, '2026-11-26', '2026-11-27', '2026-11-25','2026-11-26',
                                 frames.__getitem__, Decimal(200000), entry_suspensions=set(picks))
        self.assertEqual(audited['purchases'],0)
        result['orders'][0]['reason'] = 'ENTRY_INELIGIBLE'
        with self.assertRaises(AssertionError):
            audit_scenario(result, '2026-11-26','2026-11-27','2026-11-25','2026-11-26',
                           frames.__getitem__, Decimal(200000), entry_suspensions=set(picks))

    def test_verified_exit_halt_retains_shares_without_a_close_mark(self):
        signal, entry, exit_day = '2026-11-25', '2026-11-26', '2026-11-27'
        symbol = 'sh600000'
        frame = pd.DataFrame({'raw_open': [10,10], 'amount': [100000,100000]}, index=[signal,entry])
        orders = [dict(symbol=symbol,side='buy',shares=100,fee='5.01',cash_delta='-1006.01')]
        orders.extend(dict(symbol=f'sh600{i:03d}',side='buy',shares=0,reason='ENTRY_INELIGIBLE')
                      for i in range(1,20))
        scenario = dict(slippage_bps=10,orders=orders,net_pnl_cny=None,cash_at_scheduled_exit_cny='198993.99',
                        unresolved=[dict(symbol=symbol,shares=100,reason='SUSPENDED_OR_UNKNOWN')],
                        unresolved_close_mark_cny=None)
        args = (entry,exit_day,signal,entry,lambda _:frame,Decimal(200000),{symbol})
        result = audit_scenario(scenario,*args)
        self.assertEqual(result['pending'],1)
        self.assertFalse(result['settled'])
        with self.assertRaises(AssertionError):
            audit_scenario(dict(scenario,unresolved_close_mark_cny='0.00'),*args)

    def test_opening_window_requires_entry_and_full_holding_period(self):
        settings = dict(fixed_first_signal_date='2026-11-25',primary_hold_sessions=5,
                        secondary_hold_sessions=[1,3],independent_cohort_spacing_benchmark_sessions=5)
        days = ['2026-11-25','2026-11-26','2026-11-27','2026-11-30',
                '2026-12-01','2026-12-02','2026-12-03']
        for cut, expected in [(2,[]),(3,[1]),(4,[]),(5,[3]),(6,[]),(7,[5])]:
            with self.subTest(day=days[cut-1]):
                due = list(due_windows(settings, days[:cut]))
                self.assertEqual([window['horizon_sessions'] for _,window in due], expected)
                for signal, window in due:
                    self.assertEqual(signal,days[0])
                    self.assertEqual(window['entry_date'],days[1])
                    self.assertEqual(window['exit_date'],days[cut-1])

    def test_ex_date_index_requires_complete_pages_and_explicit_empty_response(self):
        encode = lambda obj: json.dumps(obj).encode()
        full = {'success':True,'result':{'count':101,'pages':2,'data':[{}]}}
        self.assertEqual(inspect_page(encode(full),2),(101,2,[{}]))
        self.assertRaises(ValueError,inspect_page,encode(full),1)
        empty = {'success':False,'code':9201,'message':'返回数据为空','result':None}
        self.assertEqual(inspect_page(encode(empty),1),(0,1,[]))
        self.assertRaises(ValueError,inspect_page,encode(dict(empty,code=500)),1)
