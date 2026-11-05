"""Independent small-series checks before the registered historical experiment."""
import tempfile
from pathlib import Path
import unittest

import numpy as np
import pandas as pd

from asr_factors import ALPHA158_NAMES, alpha158, asr_extra
from enrich_asr_amount import validated_amount
from github_quant_scout import retained_since
from run_asr_research import checked_baseline, identical_candidates
from run_research_iteration import digest


def fixture(n=130):
    rng = np.random.default_rng(42)
    c = 20*np.exp(np.cumsum(rng.normal(0,.01,n)))
    o = c*np.exp(rng.normal(0,.003,n))
    v = rng.integers(1000000,3000000,n).astype(float)
    return pd.DataFrame(dict(date=pd.bdate_range('2020-01-01',periods=n),open=o,close=c,
                             high=np.maximum(o,c)+.2,low=np.minimum(o,c)-.2,
                             volume_shares=v,adjust_factor=np.ones(n),amount_actual=c*v))


class ASRFactors(unittest.TestCase):
    def test_future_perturbations_do_not_change_past_features(self):
        b=fixture();bench=fixture();bench.close*=np.linspace(1,1.2,len(bench))
        future=b.copy();future.loc[90:,['open','high','low','close','amount_actual','volume_shares']]*=2
        fb=bench.copy();fb.loc[90:,'close']*=3
        pd.testing.assert_frame_equal(alpha158(b).iloc[:90],alpha158(future).iloc[:90])
        a,z=asr_extra(b,bench),asr_extra(future,fb)
        for group in a:
            self.assertEqual(a[group].shape[1],6)
            pd.testing.assert_frame_equal(a[group].iloc[:90],z[group].iloc[:90])

    def test_beta_uses_prior_calendar_pairs(self):
        b=fixture();bench=fixture();bench.close*=np.linspace(1,1.1,len(b))
        b=b.drop(index=[75,76]).reset_index(drop=True)
        rs=pd.Series(b.close.pct_change(fill_method=None).to_numpy(),index=b.date).reindex(bench.date)
        rm=bench.set_index('date').close.pct_change(fill_method=None)
        date=b.date.iloc[100];i=bench.date.tolist().index(date)
        pair=pd.concat([rs,rm],axis=1).iloc[i-60:i].dropna()
        expected=pair.iloc[:,0].cov(pair.iloc[:,1])/pair.iloc[:,1].var()
        actual=asr_extra(b,bench)['residual6'].market_beta60.iloc[100]
        self.assertAlmostEqual(actual,expected,places=6)
        altered=b.copy();altered.loc[100,'close']*=1.5
        self.assertEqual(actual,asr_extra(altered,bench)['residual6'].market_beta60.iloc[100])

    def test_alpha158_selected_formulas_against_manual_values(self):
        b=fixture(70);b.close=np.arange(1.,71.);b.open=b.close-.1;b.high=b.close+.2;b.low=b.open-.2
        b.amount_actual=b.close*b.volume_shares
        f=alpha158(b)
        self.assertEqual(f.columns.tolist(),ALPHA158_NAMES)
        self.assertEqual(f.shape,(70,158));self.assertEqual(len(set(f)),158)
        self.assertAlmostEqual(f.ROC5.iloc[-1],65/70,places=6)
        self.assertAlmostEqual(f.MA5.iloc[-1],68/70,places=6)
        self.assertAlmostEqual(f.BETA5.iloc[-1],1/70,places=6)
        self.assertAlmostEqual(f.RESI5.iloc[-1],0,places=6)
        self.assertAlmostEqual(f.RSQR5.iloc[-1],1,places=6)
        self.assertAlmostEqual(f.QTLU5.iloc[-1],69.2/70,places=6)
        self.assertAlmostEqual(f.IMAX5.iloc[-1],1,places=6)
        self.assertAlmostEqual(f.IMIN5.iloc[-1],.2,places=6)
        self.assertAlmostEqual(f.VWAP0.iloc[-1],1,places=6)
        self.assertAlmostEqual(f.OPEN0.iloc[-1],69.9/70,places=6)

    def test_constant_series_and_partial_windows(self):
        b=fixture(70);b[['open','high','low','close']]=10.;b.volume_shares=1000.;b.amount_actual=10000.
        f=alpha158(b)
        self.assertTrue(f.RSQR20.isna().all());self.assertTrue(f.CORR20.isna().all())
        self.assertAlmostEqual(f.RANK5.iloc[-1],.6,places=6)
        self.assertAlmostEqual(f.IMAX5.iloc[-1],.2,places=6)
        self.assertEqual(f.MA60.iloc[0],1.)


class ASRData(unittest.TestCase):
    def test_amount_masking_keeps_rows_and_rejects_misaligned_raw(self):
        b=fixture(3)
        for c in ['open','high','low','close']:b['raw_'+c]=b[c]
        raw=[dict(day=str(r.date),open=r.open,high=r.high,low=r.low,close=r.close,
                  volume=r.volume_shares,amount_actual=r.amount_actual) for r in b.itertuples()]
        raw[1]['amount_actual']*=100
        x,bad=validated_amount(b,raw)
        self.assertEqual(len(x),3);self.assertEqual(len(bad),1)
        self.assertTrue(np.isnan(x.amount_actual.iloc[1]))
        raw[2]['volume']+=1000
        with self.assertRaisesRegex(ValueError,'volume mismatch'):validated_amount(b,raw)

    def test_preserved_baseline_and_future_label_absence(self):
        p=pd.DataFrame(dict(date=pd.to_datetime(['2026-01-01','2026-01-02']),symbol=['sh600000']*2,forward_ret=[.01,np.nan]))
        identical_candidates(p,p.copy())
        with self.assertRaises(ValueError):identical_candidates(p.iloc[:1],p)
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'scores.pkl';p.to_pickle(f)
            old={'all_output_sha256':{f.name:digest(f)}}
            pd.testing.assert_frame_equal(checked_baseline(f,old),p)
            p.iloc[:1].to_pickle(f)
            with self.assertRaises(ValueError):checked_baseline(f,old)

    def test_star_dates_not_guessed_on_error(self):
        rows=[{'starred_at':f'2026-10-{1+i//10:02}T00:00:00Z'} for i in range(250)]
        self.assertEqual(retained_since(250,lambda page:rows[(page-1)*100:page*100],'2026-10-20T00:00:00Z'),60)
        with self.assertRaises(ValueError):retained_since(250,lambda page:[],'2026-10-20T00:00:00Z')


if __name__=='__main__':unittest.main()
