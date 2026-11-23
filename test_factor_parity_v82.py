"""Factor source compatibility cases; no returns, fitting, or network."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from asr_factor_parity_v82 import align_factors, compare_one, factor_diagnostics, factors_from_receipt, score_comparison
from feature_engine import make_features


def payload():
    return dict(fields=['code','dividOperateDate','foreAdjustFactor','backAdjustFactor','adjustFactor'],
        error_code='0',symbol='sh600000',end='2026-10-23',rows=[['sh.600000','2024-01-01','1','2','1'],['sh.600000','2026-06-01','1','3','1']])


class IndependentFactorTests(unittest.TestCase):
    def test_backward_asof_does_not_fill_before_first_known_factor(self):
        factors=pd.DataFrame(dict(date=['2025-01-03','2025-01-07'],factor=[2.,3.]))
        result=align_factors(['2025-01-02','2025-01-03','2025-01-06','2025-01-07'],factors)
        self.assertTrue(np.isnan(result[0]));np.testing.assert_equal(result[1:],[2.,2.,3.])

    def test_duplicate_or_unordered_price_dates_rejected(self):
        factors=pd.DataFrame(dict(date=['2025-01-01'],factor=[1.]))
        for dates in [['2025-01-03','2025-01-02'],['2025-01-02']*2]:
            with self.assertRaises(ValueError):align_factors(dates,factors)

    def test_actual_code_schema_and_success_are_required(self):
        for key,value in [('symbol','sz000001'),('error_code','1'),('fields',['wrong'])]:
            p=payload();p[key]=value
            with self.assertRaises(ValueError):factors_from_receipt(p,'sh600000','2026-10-23')
        p=payload();p['rows'][0][0]='sz.000001'
        with self.assertRaises(ValueError):factors_from_receipt(p,'sh600000','2026-10-23')

    def test_old_cache_cannot_cover_a_later_day(self):
        with self.assertRaisesRegex(ValueError,'cutoff'):factors_from_receipt(payload(),'sh600000','2026-11-17')

    def test_duplicate_unordered_future_or_invalid_factors_rejected(self):
        p=payload();cases=[]
        z=deepcopy(p);z['rows']+=z['rows'][-1:];cases.append(z)
        z=deepcopy(p);z['rows'].reverse();cases.append(z)
        z=deepcopy(p);z['rows'][-1][1]='2026-11-17';cases.append(z)
        for value in ['0','-1','nan','inf']:
            z=deepcopy(p);z['rows'][0][3]=value;cases.append(z)
        for case in cases:
            with self.subTest(case=case),self.assertRaises(ValueError):factors_from_receipt(case,'sh600000','2026-10-23')

    def test_constant_scale_is_distinct_from_exact_identity(self):
        r=factor_diagnostics([2.,2.,4.],[1.,1.,2.])
        self.assertEqual(r['exact_equal_rows'],0);self.assertTrue(r['anchor_shape_close_all'])
        self.assertEqual(r['first_known_reference_per_candidate_scale'],2.)
        self.assertEqual(r['max_anchor_normalized_relative_difference'],0.)

    def test_anchor_cannot_hide_different_action_jumps(self):
        r=factor_diagnostics([2.,2.,4.],[1.,1.,3.])
        self.assertFalse(r['anchor_shape_close_all']);self.assertEqual(r['max_anchor_normalized_relative_difference'],.5)

    def test_uncovered_rows_remain_in_denominator(self):
        r=factor_diagnostics([2.,2.,4.],[np.nan,1.,2.])
        self.assertEqual(r['uncovered_rows'],1);self.assertEqual(r['compared_rows'],2)
        self.assertIsNone(r['anchor_shape_close_all'])

    def test_invalid_reference_or_unequal_arrays_rejected(self):
        for a,b in [([],[]),([1.],[1.,2.]),([np.nan],[1.]),([0.],[1.])]:
            with self.assertRaises(ValueError):factor_diagnostics(a,b)

    def test_all_missing_old_identity_is_retained(self):
        result,daily,a,b=compare_one(dict(symbol='sh600000',cutoff='2026-10-23',start='2025-01-01'))
        self.assertEqual(result['status'],'NO_PRESERVED_INDEPENDENT_FACTOR');self.assertIsNone(daily)
        self.assertFalse(result['independent_factor_live_fallback_qualified']);self.assertIsNone(a);self.assertIsNone(b)

    def test_same_raw_prices_with_different_action_jumps_change_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory=Path(tmp);n=270
            dates=pd.bdate_range(end='2026-10-23',periods=n).strftime('%Y-%m-%d').tolist()
            raw=10+np.arange(n)*.03
            reference=pd.DataFrame(dict(date=dates,raw_open=raw,raw_close=raw*1.001,raw_high=raw*1.01,raw_low=raw*.99,
                                       volume=np.arange(n)+10000.,amount=np.full(n,1e8),adjust_factor=np.full(n,2.)))
            for c in ['open','close','high','low']:reference[c]=reference['raw_'+c]*reference.adjust_factor
            path=directory/'reference.parquet';reference.to_parquet(path,index=False)
            p=payload();p['rows']=[['sh.600000','2020-01-01','1','1','1'],['sh.600000',dates[-10],'1','1.5','1']]
            receipt=directory/'factors.json.gz';receipt.write_bytes(gzip.compress(json.dumps(p).encode()))
            result,daily,a,b=compare_one(dict(symbol='sh600000',start=dates[0],cutoff='2026-10-23',
                independent=dict(file=str(receipt),sha256=sha(receipt)),reference=dict(bars=str(path),bars_sha256=sha(path))))
            self.assertEqual(len(daily),n);self.assertEqual(result['feature_status'],'COMMON_ORIGINAL66_FLOAT32')
            self.assertGreater(result['max_absolute_feature_difference'],0.)
            self.assertEqual(a.symbol.tolist(),b.symbol.tolist());self.assertEqual(len(a.select_dtypes(include=['float32']).columns),66)
            self.assertFalse(result['independent_factor_live_fallback_qualified'])

    def test_score_pair_uses_identical_frozen_denominator_and_keeps_return_metrics_unknown(self):
        columns=list(make_features(pd.DataFrame(dict(open=[1.],close=[1.],high=[1.],low=[1.],volume=[1.]))).columns)
        panel=pd.DataFrame({c:np.array([1.,2.,3.],dtype='float32') for c in columns}).assign(symbol=['a','b','c'],date='2026-10-23')
        alternative=panel.copy();alternative.loc[0,columns[0]]=4.
        model=Mock();model.predict.side_effect=lambda frame:frame.iloc[:,0].to_numpy()
        bundles={name:dict(features=columns,model=model) for name in ['asr','ridge','asr_ranker_v58']}
        metrics,rankings=score_comparison(panel,alternative,bundles)
        for r in metrics.values():
            self.assertEqual(r['candidates'],3);self.assertFalse(r['complete_ranking_equal'])
            self.assertEqual(r['exact_equal_scores'],2);self.assertIsNone(r['future_return_rank_ic']);self.assertIsNone(r['trading_win_rate'])
        self.assertEqual(model.predict.call_count,6);self.assertEqual(len(rankings),6)
        with self.assertRaisesRegex(ValueError,'denominators'):score_comparison(panel,alternative.iloc[::-1],bundles)


if __name__ == '__main__':
    unittest.main()
