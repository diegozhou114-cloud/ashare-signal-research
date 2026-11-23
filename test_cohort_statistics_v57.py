"""Synthetic paired-cohort math, missingness and preserved-snapshot integration."""
from contextlib import ExitStack
from datetime import datetime,timezone
import json
import unittest
from unittest.mock import Mock,patch

import numpy as np
import pandas as pd

import asr_cohort_statistics_v57 as s
import test_comparison_v56 as fixtures

SETTINGS=dict(top_k=2,minimum_observation_sessions=120,sensitivity_lags_cohorts=[0,2,4,8])


def mature_row(a=.03,b=.01):
    return dict(horizon_status='HORIZON_OBSERVED',status='PAIRED_QUOTES_READY_EXECUTION_UNRESOLVED',
        paired_difference=a-b,models={name:dict(mean_hfq_quote_return=value,mean_raw_quote_return=value-.001,
            positive_hfq_quote_fraction=.5) for name,value in [('asr',a),('ridge',b)]})


def synthetic_snapshot():
    sessions=[str(day.date()) for day in pd.bdate_range('2026-11-16',periods=17)]
    records={};rankings={};targets={}
    symbols=['sh600000','sh600001','sz000001']
    for index,scope in [(0,'primary_source_complete'),(5,'primary_source_complete'),(10,'primary_source_complete'),
            (1,'primary_source_complete'),(0,'diagnostic_subset')]:
        key=(sessions[index],scope);records[key]=dict(signal_date=sessions[index],scope=scope,candidates=3)
        rankings[key]={name:pd.DataFrame(dict(symbol=order)) for name,order in [('asr',symbols),('ridge',symbols[::-1])]}
        targets[key]={symbol:dict(hfq_open_return_5=value,raw_open_return_5=value-.01)
            for symbol,value in zip(symbols,[.1,.02,-.1])}
    schedule=s.comparison.cohort_schedule(list(records.values()),sessions)
    return dict(evaluation_file='synthetic/evaluation.json',evaluation_sha256='synthetic-evaluation',
        market_sha256='synthetic-market',observed_at='2026-12-08T08:00:00+00:00',
        asof_session=sessions[-1],sessions=sessions,records=records,rankings=rankings,targets=targets,schedule=schedule)


class CohortMathTests(unittest.TestCase):
    def test_hac_matches_hand_computed_intercept_mean_without_correction(self):
        self.assertAlmostEqual(s.hac_mean_se([1,2,3,4],1)['standard_error'],.625)
        self.assertAlmostEqual(s.hac_mean_se([1,-1],0)['standard_error'],np.sqrt(.5))
        self.assertFalse(s.hac_mean_se([1,2,3],1)['finite_sample_multiplier'])

    def test_hac_matches_independent_bartlett_toeplitz_quadratic_form(self):
        values=np.sin(np.arange(31)/3)+np.arange(31)*.01;centered=values-values.mean()
        for lag in [0,1,2,4,8]:
            distances=np.abs(np.arange(len(values))[:,None]-np.arange(len(values))[None,:])
            kernel=np.maximum(0,1-distances/(lag+1))
            expected=np.sqrt(centered@kernel@centered)/len(values)
            self.assertAlmostEqual(s.hac_mean_se(values,lag)['standard_error'],expected,places=14)

    def test_default_bandwidth_matches_published_statsmodels_rule(self):
        for n in [24,100,250]:
            self.assertEqual(s.hac_mean_se(np.arange(n))['lags'],int(np.floor(4*(n/100)**(2/9))))

    def test_constant_difference_has_zero_se_without_a_significance_claim(self):
        rows=[mature_row(.03,.01) for _ in range(30)]
        result=s.describe_rows(rows,151,SETTINGS)
        self.assertAlmostEqual(result['hac_main']['standard_error'],0,places=14)
        self.assertIsNone(result['p_value']);self.assertIsNone(result['confidence_interval'])
        self.assertFalse(result['significance_claim']);self.assertFalse(result['model_promotion_allowed'])

    def test_hac_rejects_nonfinite_short_nonvector_and_invalid_lags(self):
        for values in [[],[1],[1,float('nan')],[[1,2],[3,4]]]:
            with self.assertRaises(ValueError):s.hac_mean_se(values)
        for lag in [-1,2,1.5,True]:
            with self.assertRaises(ValueError):s.hac_mean_se([1,2],lag)

    def test_paired_mean_is_mean_of_same_cohort_differences(self):
        rows=[mature_row(.1,.04),mature_row(-.03,.01)]
        result=s.describe_rows(rows,12,SETTINGS)
        self.assertAlmostEqual(result['paired_asr_minus_ridge_mean_hfq_quote_return'],.01)
        self.assertAlmostEqual(result['models']['asr']['mean_top_k_hfq_quote_return'],.035)
        self.assertIsNone(result['hac_main'])
        self.assertEqual(result['mature_scheduled_cohorts'],2)

    def test_missing_mature_cohort_blocks_both_pooled_estimates_without_dropping_row(self):
        missing=dict(horizon_status='HORIZON_OBSERVED',status='MISSING_REGISTERED_SIGNAL')
        result=s.describe_rows([mature_row(),missing,mature_row(-.1,.2)],200,SETTINGS)
        self.assertEqual((result['mature_scheduled_cohorts'],result['paired_ready_cohorts']),(3,2))
        self.assertIsNone(result['paired_asr_minus_ridge_mean_hfq_quote_return'])
        for model in result['models'].values():self.assertIsNone(model['mean_top_k_hfq_quote_return'])
        self.assertIsNone(result['hac_main'])

    def test_unmatured_future_cohort_is_retained_and_does_not_block_observed_cohorts(self):
        pending=dict(horizon_status='WAIT_FUTURE_SESSIONS',status='MISSING_REGISTERED_SIGNAL')
        result=s.describe_rows([mature_row(),pending],8,SETTINGS)
        self.assertEqual(result['scheduled_cohorts'],2);self.assertEqual(result['mature_scheduled_cohorts'],1)
        self.assertAlmostEqual(result['paired_asr_minus_ridge_mean_hfq_quote_return'],.02)

    def test_120_session_gate_does_not_automatically_claim_significance(self):
        rows=[mature_row(.01+i*.001,.008) for i in range(24)]
        self.assertIsNone(s.describe_rows(rows,119,SETTINGS)['hac_main'])
        result=s.describe_rows(rows,120,SETTINGS)
        self.assertEqual(set(result['hac_sensitivity']),{'0','2','4','8'})
        self.assertIsNotNone(result['hac_main']);self.assertFalse(result['model_promotion_allowed'])
        self.assertIsNone(result['qualified_win_rate'])

    def test_no_rows_yield_no_fabricated_statistics(self):
        result=s.describe_rows([],0,SETTINGS)
        self.assertEqual(result['mature_scheduled_cohorts'],0)
        self.assertFalse(result['complete_mature_stream'])
        self.assertIsNone(result['paired_asr_minus_ridge_mean_hfq_quote_return'])

    def test_selection_turnover_means_equal_weight_identity_change(self):
        self.assertAlmostEqual(s.selection_turnover(['a','b'],['b','c'],2),.5)
        self.assertIsNone(s.selection_turnover(None,['b','c'],2))
        self.assertIsNone(s.selection_turnover(['a'],['b','c'],2))
        with self.assertRaises(ValueError):s.selection_turnover(['a','a'],['b','c'],2)

    def test_schedule_keeps_overlap_and_diagnostic_signals_out_of_primary_aggregate(self):
        report=s.cohort_report(synthetic_snapshot(),SETTINGS)
        self.assertEqual(report['primary_statistics']['mature_scheduled_cohorts'],3)
        self.assertEqual(len(report['secondary_signals']),2)
        self.assertTrue(all(not row['pooled'] for row in report['secondary_signals']))
        self.assertEqual(len(report['primary_cohorts']),4)

    def test_missing_scheduled_signal_does_not_shift_schedule_or_turnover_to_nearest(self):
        snapshot=synthetic_snapshot();key=(snapshot['sessions'][5],'primary_source_complete')
        del snapshot['records'][key];snapshot['schedule']=s.comparison.cohort_schedule(list(snapshot['records'].values()),snapshot['sessions'])
        report=s.cohort_report(snapshot,SETTINGS);rows=report['primary_cohorts']
        self.assertEqual(rows[1]['status'],'MISSING_REGISTERED_SIGNAL')
        self.assertIsNone(rows[2]['models']['asr']['selection_turnover_from_previous_scheduled_cohort'])
        self.assertIsNone(report['primary_statistics']['paired_asr_minus_ridge_mean_hfq_quote_return'])

    def test_one_missing_top_quote_blocks_both_models_and_pooled_differences(self):
        snapshot=synthetic_snapshot();key=(snapshot['sessions'][5],'primary_source_complete')
        snapshot['targets'][key]['sz000001']['hfq_open_return_5']=None
        report=s.cohort_report(snapshot,SETTINGS);row=report['primary_cohorts'][1]
        self.assertEqual(row['status'],'UNRESOLVED_PAIRED_QUOTES')
        for model in row['models'].values():self.assertIsNone(model['mean_hfq_quote_return'])
        self.assertIsNone(report['primary_statistics']['paired_asr_minus_ridge_mean_hfq_quote_return'])

    def test_diagnostic_alone_never_creates_primary_anchor_or_statistics(self):
        snapshot=synthetic_snapshot()
        snapshot['records']={key:value for key,value in snapshot['records'].items() if key[1]=='diagnostic_subset'}
        snapshot['schedule']=s.comparison.cohort_schedule(list(snapshot['records'].values()),snapshot['sessions'])
        report=s.cohort_report(snapshot,SETTINGS)
        self.assertIsNone(report['primary_anchor']);self.assertEqual(report['primary_cohorts'],[])
        self.assertEqual(len(report['secondary_signals']),1)

    def test_canonical_vintage_is_earliest_clock_and_hash_never_best_return(self):
        a=dict(asof_session='2026-11-16',observed_at='2026-11-16T16:10:00+08:00',market_sha256='a',evaluation_sha256='a')
        b=dict(a,observed_at='2026-11-16T08:09:00+00:00',market_sha256='b',evaluation_sha256='b')
        self.assertEqual(s.canonical_vintages([a,b]),{'2026-11-16':'b'})
        self.assertEqual(s.canonical_vintages([b,a]),{'2026-11-16':'b'})


class CohortIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.DailyComparisonTests();self.case.setUp();self.addCleanup(self.case.doCleanups)
        self.stack=ExitStack();self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(s,'ROOT',self.case.root))
        clock=Mock(wraps=datetime);clock.now.return_value=datetime(2026,11,16,8,10,tzinfo=timezone.utc)
        self.stack.enter_context(patch.object(s,'datetime',clock))
        self.case.flow();self.case.commit()
        self.path=next((self.case.pub/'evaluations').glob('*/evaluation.json'))

    def test_preserved_snapshot_recomputes_and_remains_pending(self):
        snapshot=s.verify_snapshot(self.path,self.case.spec)
        report=s.cohort_report(snapshot,SETTINGS)
        self.assertEqual(report['primary_statistics']['mature_scheduled_cohorts'],0)
        self.assertEqual(len(report['primary_cohorts']),1)
        self.assertIsNone(report['primary_statistics']['hac_main'])

    def test_changed_saved_target_cannot_create_a_positive_label(self):
        evaluation=json.loads(self.path.read_text());summary=evaluation['signals'][0]
        target=self.case.root/summary['targets_file'];values=json.loads(target.read_text())
        next(iter(values.values()))['hfq_open_return_5']=.5;target.write_text(json.dumps(values))
        summary['targets_sha256']=s.sha(target);self.path.write_text(json.dumps(evaluation));self.case.commit()
        with self.assertRaisesRegex(ValueError,'Changed quote target arithmetic'):s.verify_snapshot(self.path,self.case.spec)

    def test_changed_published_metrics_are_recomputed_instead_of_trusted(self):
        evaluation=json.loads(self.path.read_text());evaluation['signals'][0]['quote_prediction_diagnostics']['models']['asr']['top_k_mean_hfq_quote_return']=.5
        self.path.write_text(json.dumps(evaluation));self.case.commit()
        with self.assertRaisesRegex(ValueError,'Changed signal summary'):s.verify_snapshot(self.path,self.case.spec)

    def test_missing_record_or_changed_calendar_does_not_pass_input_binding(self):
        evaluation=json.loads(self.path.read_text());evaluation['signal_record_sha256']={}
        self.path.write_text(json.dumps(evaluation));self.case.commit()
        with self.assertRaisesRegex(ValueError,'Wrong evaluation input key'):s.verify_snapshot(self.path,self.case.spec)

    def test_uncommitted_evaluation_is_rejected(self):
        self.path.write_text(self.path.read_text()+' ')
        with self.assertRaisesRegex(ValueError,'Uncommitted cohort evidence'):s.verify_snapshot(self.path,self.case.spec)

    def test_summary_run_is_input_bound_and_refuses_duplicate_outputs(self):
        settings=dict(SETTINGS,top_k=self.case.spec['top_k'],evaluation_root=str((self.case.pub/'evaluations').relative_to(self.case.root)))
        contract=self.case.save('cohort_contract.json',settings)
        with patch.object(s,'SPEC',contract),patch.object(s,'PUB',self.case.root/'summary'),patch.object(s,'load_spec',return_value=(settings,'synthetic-freeze')):
            path=s.run();result=json.loads(path.read_text());before=s.sha(path)
            self.assertEqual(len(result['snapshots']),1)
            self.assertTrue(result['snapshots_are_not_independent_samples'])
            self.assertFalse(result['pooled_across_vintages']);self.assertFalse(result['model_promotion_allowed'])
            with self.assertRaises(FileExistsError):s.run()
            self.assertEqual(s.sha(path),before)

    def test_unfinished_evaluation_cannot_be_silently_omitted(self):
        settings=dict(SETTINGS,top_k=self.case.spec['top_k'],evaluation_root=str((self.case.pub/'evaluations').relative_to(self.case.root)))
        (self.case.pub/'evaluations/unfinished_fixture').mkdir()
        with patch.object(s,'load_spec',return_value=(settings,'synthetic-freeze')):
            with self.assertRaisesRegex(ValueError,'Incomplete evaluation'):s.run()


if __name__=='__main__':unittest.main()
