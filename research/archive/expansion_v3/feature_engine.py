"""因果量价特征；不是完整Alpha158，无财务/历史行业数据。"""
import numpy as np
import pandas as pd
FEATURE_VERSION='price_volume_66_hfq_v2'

def make_features(b):
    c,o,h,l,v=[b[x].astype(float) for x in ['close','open','high','low','volume']]
    c=c.where(c>0); v=v.where(v>0)
    r=c.pct_change(fill_method=None); x={}
    x['body']=c/o-1
    x['range']=(h-l)/c
    x['upper_shadow']=(h-pd.concat([o,c],axis=1).max(axis=1))/c
    x['lower_shadow']=(pd.concat([o,c],axis=1).min(axis=1)-l)/c
    x['gap']=o/c.shift(1)-1
    x['close_location']=(c-l)/(h-l).replace(0,np.nan)
    for w in [5,10,20,60,120]:
        x[f'ret_{w}']=c/c.shift(w)-1
        x[f'ma_{w}']=c/c.rolling(w).mean()-1
        x[f'vol_{w}']=r.rolling(w).std()
        x[f'volratio_{w}']=v/v.rolling(w).mean()-1
        x[f'volcv_{w}']=v.rolling(w).std()/v.rolling(w).mean()
        x[f'range_{w}']=((h-l)/c).rolling(w).mean()
        x[f'high_{w}']=c/h.rolling(w).max()-1
        x[f'low_{w}']=c/l.rolling(w).min()-1
        x[f'rsv_{w}']=(c-l.rolling(w).min())/(h.rolling(w).max()-l.rolling(w).min()).replace(0,np.nan)
        x[f'upfrac_{w}']=(r>0).astype(float).rolling(w).mean()
        x[f'pv_corr_{w}']=r.rolling(w).corr(np.log(v).diff())
    x['ret_1']=r
    x['ret_2']=c/c.shift(2)-1
    x['ret_3']=c/c.shift(3)-1
    tr=pd.concat([(h-l),(h-c.shift(1)).abs(),(l-c.shift(1)).abs()],axis=1).max(axis=1)
    x['atr14']=tr.rolling(14).mean()/c
    up=r.clip(lower=0).rolling(14).mean(); dn=(-r.clip(upper=0)).rolling(14).mean()
    x['rsi14']=up/(up+dn).replace(0,np.nan)
    return pd.DataFrame(x,index=b.index).replace([np.inf,-np.inf],np.nan)

if __name__=='__main__':
    rng=np.random.default_rng(42);n=360;c=np.exp(np.cumsum(rng.normal(0,.01,n)))*10
    b=pd.DataFrame({'close':c,'open':c*.999,'high':c*1.02,'low':c*.98,'volume':rng.integers(1000,10000,n)})
    a=make_features(b); b.loc[250:,'close']*=2; z=make_features(b)
    pd.testing.assert_frame_equal(a.iloc[:250],z.iloc[:250])
    assert not np.isinf(a.to_numpy()).any()
    print('PASS: 未来数据修改不影响过去特征，特征数',len(a.columns))
