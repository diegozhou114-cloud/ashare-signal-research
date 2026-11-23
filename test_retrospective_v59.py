"""Synthetic tests for chronological selection, exact quotes and complete denominators."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_retrospective_v59 as r
import test_ranker_candidate_v58 as fixtures
from model_pipeline_v3 import prepare


class ChronologyTests(unittest.TestCase):
    def fixture(self):
        f=fixtures.RankerInputTests();f.setUp()
        panel,columns,bench=prepare(f.universe,f.bars,f.cfg)
        fold=dict(train_start=f.window['train_start'],train_end=f.window['train_end'],
            last_train_label=f.window['label_cutoff'],train_rows=62,train_dates=31,
            test_start=str(bench.index[307].date()))
        return f,panel,columns,fold

    def test_counts_and_label_boundaries_match(self):
        _,panel,_,fold=self.fixture();rows=r.training_rows(panel,fold)
        self.assertEqual(len(rows),62)
        self.assertTrue(rows.label_end.lt(fold['test_start']).all())

    def test_future_bar_mutation_does_not_change_training_inputs_or_targets(self):
        f,panel,_,fold=self.fixture();before=r.training_rows(panel,fold)
        for bars in f.bars.values():
            bars.loc[bars.date.ge(fold['test_start']),['open','close','high','low','volume','amount']] *= 17
        changed,_,_=prepare(f.universe,f.bars,f.cfg)
        pd.testing.assert_frame_equal(before,r.training_rows(changed,fold))

    def test_original_row_count_mismatch_fails(self):
        _,panel,_,fold=self.fixture();fold['train_rows']+=1
        with self.assertRaisesRegex(ValueError,'count'):r.training_rows(panel,fold)

    def test_label_on_first_test_date_is_not_mature_training(self):
        _,panel,_,fold=self.fixture();fold['test_start']=fold['last_train_label']
        with self.assertRaisesRegex(ValueError,'leakage'):r.training_rows(panel,fold)


class SharedInputTests(unittest.TestCase):
    def build(self,root,missing=False):
        canonical=pd.DataFrame(dict(date=pd.to_datetime(['2020-01-02']*2),symbol=['a','b'],asr=[1.,2.],ridge=[2.,1.]))
        canonical.to_parquet(root/'canonical.parquet',index=False)
        features=pd.DataFrame(dict(date=pd.to_datetime(['2020-01-02']*3),symbol=['a','b','excluded'],
            f0=np.array([1,2,3],dtype='float32'),forward_ret=[999.,-999.,-9999.]))
        if missing:features=features[features.symbol.ne('b')]
        features.to_parquet(root/'features.parquet',index=False)
        manifest=dict(results=[dict(symbol='fixture',file='features.parquet',sha256=r.sha(root/'features.parquet'),features=['f0'])])
        (root/'manifest.json').write_text(json.dumps(manifest))
        return dict(feature_manifest='manifest.json',feature_root='.',canonical_scores='canonical.parquet',canonical_score_rows=2)

    def test_cached_labels_not_read_and_prior_risk_exclusion_retained(self):
        with tempfile.TemporaryDirectory() as name,patch.object(r,'ROOT',Path(name)):
            panel=r.common_features(self.build(Path(name)),['f0'])
            self.assertEqual(panel.symbol.tolist(),['a','b'])
            self.assertNotIn('forward_ret',panel.columns)
            self.assertEqual(panel.f0.dtype,np.dtype('float32'))

    def test_missing_shared_feature_cannot_shrink_decisions(self):
        with tempfile.TemporaryDirectory() as name,patch.object(r,'ROOT',Path(name)):
            with self.assertRaisesRegex(ValueError,'shrink'):
                r.common_features(self.build(Path(name),missing=True),['f0'])


class ExactQuoteTests(unittest.TestCase):
    def setUp(self):
        self.sessions=pd.bdate_range('2020-01-02',periods=12)
        self.decisions=pd.DataFrame(dict(date=[self.sessions[0],self.sessions[-1]],symbol='sh600000'))
        self.bars=pd.DataFrame(dict(date=self.sessions,open=np.arange(12)+10.,raw_open=np.arange(12)+5.,
            volume=1000,is_st=False,is_suspended=False,source_row_valid=True))

    def result(self,bars=None):return r.quote_rows(self.decisions,self.bars if bars is None else bars,self.sessions)

    def test_exact_h5_and_raw_hfq_are_separate(self):
        out=self.result()
        self.assertAlmostEqual(out.hfq_open_return_5.iloc[0],16/11-1)
        self.assertAlmostEqual(out.raw_open_return_5.iloc[0],11/6-1)
        self.assertEqual(out.status.iloc[1],'UNMATURED_EXACT_HORIZON')
        self.assertTrue(pd.isna(out.hfq_open_return_5.iloc[1]))

    def test_missing_exact_exit_never_moves_to_nearest(self):
        out=self.result(self.bars[self.bars.date.ne(self.sessions[6])])
        self.assertEqual(out.status.iloc[0],'EXACT_LEG_MISSING')
        self.assertTrue(pd.isna(out.hfq_open_return_5.iloc[0]))

    def test_zero_volume_known_no_trade(self):
        self.bars.loc[1,'volume']=0
        self.assertEqual(self.result().status.iloc[0],'KNOWN_NO_TRADE')

    def test_suspension_known_no_trade(self):
        self.bars.loc[6,'is_suspended']=True
        self.assertEqual(self.result().status.iloc[0],'KNOWN_NO_TRADE')

    def test_known_risk_warning_unresolved(self):
        self.bars.loc[6,'is_st']=True
        self.assertEqual(self.result().status.iloc[0],'KNOWN_RISK_WARNING')

    def test_known_locked_limit_unresolved(self):
        self.bars['limit_locked']=False;self.bars.loc[1,'limit_locked']=True
        self.assertEqual(self.result().status.iloc[0],'KNOWN_LIMIT_LOCKED')

    def test_invalid_source_leg_unresolved(self):
        self.bars.loc[1,'source_row_valid']=False
        self.assertEqual(self.result().status.iloc[0],'INVALID_SOURCE_LEG')

    def test_nonpositive_price_unresolved(self):
        self.bars.loc[6,'raw_open']=0
        self.assertEqual(self.result().status.iloc[0],'INVALID_PRICE')

    def test_duplicate_source_dates_rejected(self):
        with self.assertRaisesRegex(ValueError,'Duplicate'):
            self.result(pd.concat([self.bars,self.bars.iloc[[0]]]))


class AggregateTests(unittest.TestCase):
    def row(self,asr=.1,ridge=.05,candidate=.2,mature=True,ready=True):
        return dict(mature=mature,status='ALL_THREE_TOP_K_QUOTES_READY' if ready else 'UNRESOLVED',
            models={n:dict(top_k_mean_hfq_quote_return=v) for n,v in [('asr',asr),('ridge',ridge),('asr_ranker_v58',candidate)]},
            candidate_minus_asr_mean_hfq_quote_return=candidate-asr if ready else None,
            candidate_minus_ridge_mean_hfq_quote_return=candidate-ridge if ready else None)

    def test_all_complete_hand_calculated_equal_cohort_means(self):
        out=r.aggregate([self.row(),self.row(candidate=.0)])
        self.assertAlmostEqual(out['strict_model_mean_hfq_quote_return']['asr_ranker_v58'],.1)
        self.assertAlmostEqual(out['strict_candidate_minus_asr_mean_hfq_quote_return'],0)
        self.assertIsNone(out['qualified_win_rate'])

    def test_missing_mature_cohort_blocks_all_primary_means(self):
        out=r.aggregate([self.row(),self.row(ready=False)])
        self.assertEqual(out['unresolved_mature_cohorts'],1)
        self.assertTrue(all(v is None for v in out['strict_model_mean_hfq_quote_return'].values()))
        self.assertEqual(out['ready_cohort_candidate_higher_counts']['asr'],1)
        self.assertTrue(out['counts_are_conditional_not_probabilities'])

    def test_unmatured_cohort_retained_without_becoming_missing_mature(self):
        out=r.aggregate([self.row(),self.row(mature=False,ready=False)])
        self.assertEqual(out['planned_cohorts'],2)
        self.assertEqual(out['mature_cohorts'],1)
        self.assertTrue(out['complete_mature_stream'])

    def test_empty_signal_day_keeps_scheduled_cohort(self):
        days=pd.bdate_range('2020-01-02',periods=12)
        frame=pd.DataFrame(columns=['date','symbol',*r.MODELS])
        row=r.summarize_cohort(days[0],frame,pd.DataFrame(),days,20)
        self.assertTrue(row['mature']);self.assertEqual(row['candidates'],0)
        self.assertEqual(row['status'],'UNDER_REGISTERED_TOP_K')
        self.assertFalse(r.aggregate([row])['complete_mature_stream'])


if __name__=='__main__':unittest.main()
