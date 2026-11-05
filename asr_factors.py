"""Causal ASR challengers and a pandas adaptation of Qlib's MIT Alpha158.

Formula provenance: research/vendor/qlib_alpha158/{loader.py,LICENSE,upstream.json}.
Uses ASR adjusted prices and RAW share volume, not Qlib's complete data pipeline.
"""
import numpy as np
import pandas as pd

WINDOWS = (5, 10, 20, 30, 60)
FAMILIES = ('ROC MA STD BETA RSQR RESI MAX MIN QTLU QTLD RANK RSV IMAX IMIN IMXD '
            'CORR CORD CNTP CNTN CNTD SUMP SUMN SUMD VMA VSTD WVMA VSUMP VSUMN VSUMD').split()
KBAR = 'KMID KLEN KMID2 KUP KUP2 KLOW KLOW2 KSFT KSFT2'.split()
ALPHA158_NAMES = KBAR+['OPEN0','HIGH0','LOW0','VWAP0']+[f'{f}{w}' for f in FAMILIES for w in WINDOWS]


def asr_extra(b, benchmark):
    """Each group has six features. Market beta uses prior calendar sessions."""
    c, o, a = b.close, b.open, b.amount_actual
    r = c.pct_change(fill_method=None)
    surprise = np.log(a/a.shift(1).rolling(20).mean())
    idx = pd.DatetimeIndex(benchmark.date)
    market = benchmark.set_index('date').close.pct_change(fill_method=None)
    stock = pd.Series(r.to_numpy(), index=b.date).reindex(idx)
    paired_market = market.where(stock.notna())
    beta = (stock.rolling(60, min_periods=40).cov(paired_market)/
            paired_market.rolling(60, min_periods=40).var()).shift(1)
    beta = pd.Series(b.date.map(beta).to_numpy(), index=b.index)
    market_here = pd.Series(b.date.map(market).to_numpy(), index=b.index)
    residual = r-beta*market_here
    on = np.log(o/c.shift(1))
    intra = np.log(c/o)
    on5, in5 = on.rolling(5).sum(), intra.rolling(5).sum()
    on20, in20 = on.rolling(20).sum(), intra.rolling(20).sum()
    groups = {
        'residual6': pd.DataFrame({
            'market_beta60': beta,
            'residual_reversal3': -residual.rolling(3).sum(),
            'residual_reversal5': -residual.rolling(5).sum(),
            'residual_vol20': residual.rolling(20).std(),
            'residual_pressure': -residual/residual.shift(1).rolling(20).std()*surprise,
            'residual_pressure3': -residual.rolling(3).sum()*surprise}),
        'components6': pd.DataFrame({
            'overnight5': on5, 'intraday5': in5, 'overnight20': on20,
            'intraday20': in20, 'overnight_minus_intraday5': on5-in5,
            'overnight_minus_intraday20': on20-in20}),
        'liquidity6': pd.DataFrame({
            'amihud20': (r.abs()/a*1e8).rolling(20).mean(),
            'log_actual_amount20': np.log(a.rolling(20).mean()),
            'log_amount_surprise': surprise,
            'amount_cv20': a.rolling(20).std()/a.rolling(20).mean(),
            'close_vs_vwap': c/(a/b.volume_shares*b.adjust_factor)-1,
            'return_amount_pressure': -r*surprise})}
    return {k:v.replace([np.inf,-np.inf],np.nan).astype('float32') for k,v in groups.items()}


def _corr(x, y, w):
    pair = x.notna() & y.notna()
    x, y = x.where(pair), y.where(pair)
    corr = x.rolling(w, min_periods=1).corr(y)
    constant = np.isclose(x.rolling(w, min_periods=1).std(),0,atol=2e-5) | np.isclose(y.rolling(w, min_periods=1).std(),0,atol=2e-5)
    return corr.mask(constant)


def alpha158(b):
    """158 official formulas, adapted input conventions; partial windows allowed.

    Upstream calls its MIN enabling flag LOW. Default formulas still name it MIN.
    No learned normalization/imputation here; training-only ASR estimators handle it.
    """
    c, o, h, l, v = b.close, b.open, b.high, b.low, b.volume_shares
    eps = 1e-12
    span, body = h-l, c-o
    upper, lower = h-np.maximum(o,c), np.minimum(o,c)-l
    shift = 2*c-h-l
    d = dict(zip(KBAR, [body/o,span/o,body/(span+eps),upper/o,upper/(span+eps),
                        lower/o,lower/(span+eps),shift/o,shift/(span+eps)]))
    d.update(OPEN0=o/c, HIGH0=h/c, LOW0=l/c,
             VWAP0=(b.amount_actual/v*b.adjust_factor)/c)
    dc, dv = c.diff(), v.diff()
    weighted = c.pct_change(fill_method=None).abs()*v
    t = pd.Series(np.arange(len(c), dtype=float), index=c.index).where(c.notna())
    for w in WINDOWS:
        cr, vr = c.rolling(w,min_periods=1), v.rolling(w,min_periods=1)
        tr = t.rolling(w,min_periods=1)
        cov, var = cr.cov(t), tr.var()
        slope = cov/var
        rsq = (cov*cov/(cr.var()*var)).mask(np.isclose(cr.std(),0,atol=2e-5))
        imax = h.rolling(w,min_periods=1).apply(lambda x:x.argmax()+1,raw=True)/w
        imin = l.rolling(w,min_periods=1).apply(lambda x:x.argmin()+1,raw=True)/w
        maxh, minl = h.rolling(w,min_periods=1).max(), l.rolling(w,min_periods=1).min()
        up = c.gt(c.shift(1)).astype(float).rolling(w,min_periods=1).mean()
        down = c.lt(c.shift(1)).astype(float).rolling(w,min_periods=1).mean()
        pos = dc.clip(lower=0).rolling(w,min_periods=1).sum()
        neg = (-dc).clip(lower=0).rolling(w,min_periods=1).sum()
        absd = dc.abs().rolling(w,min_periods=1).sum()+eps
        vp = dv.clip(lower=0).rolling(w,min_periods=1).sum()
        vn = (-dv).clip(lower=0).rolling(w,min_periods=1).sum()
        av = dv.abs().rolling(w,min_periods=1).sum()+eps
        wr = weighted.rolling(w,min_periods=1)
        values = [c.shift(w)/c,cr.mean()/c,cr.std()/c,slope/c,rsq,
                  (c-cr.mean()-slope*(t-tr.mean()))/c,maxh/c,minl/c,
                  cr.quantile(.8)/c,cr.quantile(.2)/c,cr.rank(pct=True),
                  (c-minl)/(maxh-minl+eps),imax,imin,imax-imin,
                  _corr(c,np.log(v+1),w),_corr(c/c.shift(1),np.log(v/v.shift(1)+1),w),
                  up,down,up-down,pos/absd,neg/absd,(pos-neg)/absd,
                  vr.mean()/(v+eps),vr.std()/(v+eps),wr.std()/(wr.mean()+eps),
                  vp/av,vn/av,(vp-vn)/av]
        d.update({f'{name}{w}':value for name,value in zip(FAMILIES,values)})
    return pd.DataFrame(d, index=b.index)[ALPHA158_NAMES].replace([np.inf,-np.inf],np.nan).astype('float32')
