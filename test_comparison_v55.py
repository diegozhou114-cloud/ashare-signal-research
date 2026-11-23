"""Maturity/identity/missing-data tests; synthetic price targets are not market results."""
import unittest

import pandas as pd

import asr_comparison_v55 as c


SESSIONS=['2026-11-13','2026-11-16','2026-11-17','2026-11-18','2026-11-19','2026-11-20','2026-11-23']
RECORD=dict(signal_date='2026-11-13',source_generated_at='2026-11-13T07:49:00+00:00',registered_at='2026-11-13T08:30:00+00:00')


def bars():
    return pd.DataFrame(dict(date=SESSIONS[1:],open=[100,101,102,103,104,110],raw_open=[10,10.1,10.2,10.3,10.4,9],volume=[1000]*6))


def ranking(symbols,scores=None):
    return pd.DataFrame(dict(date=['2026-11-13']*len(symbols),symbol=symbols,score=scores or list(range(len(symbols),0,-1))))


class ComparisonTests(unittest.TestCase):
    def test_no_future_sessions_yields_pending_with_no_fabricated_dates_or_returns(self):
        target=c.quote_target(RECORD,SESSIONS[:1],None,'2026-11-13T08:00:00+00:00')
        self.assertEqual(target['status'],'WAIT_FUTURE_SESSIONS')
        self.assertIsNone(target['entry_date']);self.assertIsNone(target['exit_date'])
        self.assertIsNone(target['hfq_open_return_5']);self.assertIsNone(target['qualified_win_rate'])

    def test_five_observed_future_sessions_do_not_mature_sixth_open_label(self):
        window=c.horizon('2026-11-13',SESSIONS[:-1])
        self.assertEqual(window['entry_date'],'2026-11-16')
        self.assertIsNone(window['exit_date'])
        self.assertEqual(window['status'],'WAIT_FUTURE_SESSIONS')

    def test_observed_calendar_not_weekday_arithmetic_handles_a_long_closure(self):
        actual=['2026-09-30','2026-10-08','2026-10-09','2026-10-12','2026-10-13','2026-10-14','2026-10-15']
        self.assertEqual(c.horizon(actual[0],actual)['exit_date'],'2026-10-15')

    def test_same_price_vintage_produces_distinct_hfq_and_raw_quote_diagnostics(self):
        target=c.quote_target(RECORD,SESSIONS,bars(),'2026-11-23T08:00:00+00:00')
        self.assertAlmostEqual(target['hfq_open_return_5'],.1)
        self.assertAlmostEqual(target['raw_open_return_5'],-.1)
        self.assertEqual(target['execution_status'],'UNRESOLVED')
        self.assertIsNone(target['qualified_win_rate'])

    def test_exact_entry_missing_never_moves_to_next_available_bar(self):
        target=c.quote_target(RECORD,SESSIONS,bars().iloc[1:],'2026-11-23T08:00:00+00:00')
        self.assertEqual(target['status'],'UNRESOLVED_EXACT_BAR_MISSING')
        self.assertIsNone(target['hfq_open_return_5'])

    def test_suspension_risk_and_locked_limit_do_not_become_profitable_labels(self):
        for column,value,reason in [('volume',0,'UNRESOLVED_KNOWN_NO_TRADE'),('tradestatus','0','UNRESOLVED_KNOWN_NO_TRADE'),
                ('isST','1','UNRESOLVED_FUTURE_RISK_STATE'),('limit_locked',True,'UNRESOLVED_LIMIT_LOCKED')]:
            b=bars().copy();b[column]=value
            target=c.quote_target(RECORD,SESSIONS,b,'2026-11-23T08:00:00+00:00')
            self.assertEqual(target['status'],reason)
            self.assertIsNone(target['hfq_open_return_5'])

    def test_signal_after_entry_open_is_rejected(self):
        late=dict(RECORD,registered_at='2026-11-16T01:30:00+00:00')
        with self.assertRaises(ValueError):c.quote_target(late,SESSIONS,bars(),'2026-11-23T08:00:00+00:00')

    def test_exit_quote_before_exit_open_is_rejected(self):
        with self.assertRaises(ValueError):c.quote_target(RECORD,SESSIONS,bars(),'2026-11-23T01:29:00+00:00')

    def test_nan_and_nonpositive_quotes_do_not_produce_targets(self):
        for value in [float('nan'),0,-1]:
            b=bars();b['open']=b.open.astype(float);b.loc[0,'open']=value
            self.assertIsNone(c.quote_target(RECORD,SESSIONS,b,'2026-11-23T08:00:00+00:00')['hfq_open_return_5'])

    def test_candidate_sets_order_dates_and_finite_scores_are_shared(self):
        a=ranking(['sh600001','sh600002'])
        self.assertEqual(c.pair_symbols(dict(asr=a,ridge=a),'2026-11-13'),['sh600001','sh600002'])
        corrupt=[ranking(['sh600001']),ranking(['sh600002','sh600001'],[1,2]),
            ranking(['sh600001','sh600001']),a.assign(date='2026-11-12'),a.assign(score=float('nan'))]
        for b in corrupt:
            with self.assertRaises(ValueError):c.pair_symbols(dict(asr=a,ridge=b),'2026-11-13')

    def test_one_model_missing_top_target_blocks_both_aggregate_diagnostics(self):
        rankings=dict(asr=ranking(['sh600001','sh600002']),ridge=ranking(['sh600002','sh600001']))
        values={'sh600001':{'hfq_open_return_5':.1},'sh600002':{'hfq_open_return_5':None}}
        result=c.quote_metrics(rankings,values,top_k=1)
        self.assertFalse(result['paired_top_k_quotes_ready'])
        for row in result['models'].values():self.assertIsNone(row['top_k_mean_hfq_quote_return'])

    def test_paired_quote_difference_and_rank_ic_are_mathematical_not_win_rates(self):
        rankings=dict(asr=ranking(['sh600001','sh600002']),ridge=ranking(['sh600002','sh600001']))
        values={'sh600001':{'hfq_open_return_5':.1},'sh600002':{'hfq_open_return_5':-.1}}
        result=c.quote_metrics(rankings,values,top_k=1)
        self.assertAlmostEqual(result['paired_asr_minus_ridge_mean_quote_return'],.2)
        self.assertAlmostEqual(result['models']['asr']['all_candidate_spearman'],1.)
        self.assertIsNone(result['qualified_win_rate']);self.assertIsNone(result['whole_history_net_metrics'])

    def test_primary_schedule_does_not_move_past_missing_cohorts_or_use_diagnostic_anchor(self):
        sessions=[str(d.date()) for d in pd.bdate_range('2026-11-13',periods=16)]
        records=[dict(signal_date=sessions[0],scope='diagnostic_subset'),dict(signal_date=sessions[1],scope='primary_source_complete'),dict(signal_date=sessions[11],scope='primary_source_complete')]
        result=c.cohort_schedule(records,sessions)
        self.assertEqual(result['anchor'],sessions[1])
        self.assertEqual(result['scheduled'],[sessions[1],sessions[6],sessions[11]])
        self.assertEqual(result['missing_signals'],[sessions[6]])
        self.assertIsNone(c.cohort_schedule(records[:1],sessions)['anchor'])

    def test_known_benchmark_session_cannot_disappear_or_shift_horizons(self):
        c.calendar_extension(SESSIONS[:-1],SESSIONS)
        with self.assertRaises(ValueError):c.calendar_extension(SESSIONS,SESSIONS[:2]+SESSIONS[3:])
        with self.assertRaises(ValueError):c.calendar_extension(SESSIONS,SESSIONS[:-1])
        with self.assertRaises(ValueError):c.calendar_dates([['2026-11-13'],['2026-11-13']])


if __name__=='__main__':unittest.main()
