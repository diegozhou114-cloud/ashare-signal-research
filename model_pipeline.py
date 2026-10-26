"""按时间滚动训练与样本外评估。所有信号于收盘生成，最早下一交易日开盘成交。"""
import json, warnings, hashlib
from pathlib import Path
import numpy as np
import pandas as pd
import joblib
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
warnings.filterwarnings('ignore',category=FutureWarning)
from lightgbm import LGBMRegressor
from feature_engine import make_features,FEATURE_VERSION
from data_sources import ROOT

def prepare(universe,bars,cfg):
    bench=bars['sh000300'].set_index('date').sort_index()
    pieces=[]; fc=None
    for row in universe.itertuples():
        if row.symbol not in bars:continue
        b=bars[row.symbol].sort_values('date').reset_index(drop=True)
        x=make_features(b);fc=x.columns.tolist()
        x['symbol']=row.symbol;x['date']=b.date
        x['close']=b.close;x['open']=b.open;x['volume']=b.volume
        x['turnover_proxy']=b.amount.rolling(20).mean()
        x['age']=np.arange(len(b))
        cal=pd.Series(bench.index,index=bench.index)
        entry_dates=cal.shift(-1);end_dates=cal.shift(-1-cfg['horizon'])
        aligned_open=b.set_index('date').open.reindex(bench.index)
        future_return=aligned_open.shift(-1-cfg['horizon'])/aligned_open.shift(-1)-1
        x['entry_date']=b.date.map(entry_dates);x['label_end']=b.date.map(end_dates)
        x['forward_ret']=b.date.map(future_return)
        x['liq_ok']=(x.turnover_proxy>=cfg['min_daily_turnover_cny'])&(x.age>=250)&(b.volume>0)
        pieces.append(x)
    panel=pd.concat(pieces,ignore_index=True).sort_values(['date','symbol'])
    br=(bench.open.shift(-1-cfg['horizon'])/bench.open.shift(-1)-1)
    panel['bench_ret']=panel.date.map(br)
    panel['excess']=panel.forward_ret-panel.bench_ret
    # 标签是当日横截面未来收益排名，不是可解释为盈利概率的分类标签。
    panel['target']=panel.groupby('date').excess.rank(pct=True)-.5
    panel.loc[panel.excess.isna(),'target']=np.nan
    panel=panel[panel.date.isin(bench.index)]
    return panel,fc,bench

def make_model(kind,cfg):
    if kind=='lightgbm':
        return LGBMRegressor(n_estimators=100,num_leaves=15,max_depth=5,learning_rate=.04,min_child_samples=180,reg_lambda=20,subsample=.8,subsample_freq=1,colsample_bytree=.8,n_jobs=1,random_state=cfg['seed'],verbosity=-1)
    return make_pipeline(SimpleImputer(strategy='median',add_indicator=True),StandardScaler(),Ridge(alpha=1000))

def fit_model(kind,p,fc,cfg):
    p=p[p.liq_ok&p.target.notna()]
    m=make_model(kind,cfg);m.fit(p[fc].astype('float32'),p.target)
    return m,len(p)

def walkforward(panel,fc,cfg):
    ds=np.array(sorted(panel.loc[panel.target.notna(),'date'].unique()))
    # 固定3个126交易日测试窗；每个训练窗最多756交易日，按标签结束时间purge。
    start=max(600,len(ds)-378); preds=[]; audit=[]
    for fold,a in enumerate(range(start,len(ds),126)):
        d0=pd.Timestamp(ds[a]);d1=pd.Timestamp(ds[min(a+125,len(ds)-1)])
        tr=panel[(panel.date<d0)&(panel.label_end<d0)]
        train_ds=sorted(tr.date.unique())[-756:]
        tr=tr[tr.date.isin(train_ds)]
        te=panel[(panel.date>=d0)&(panel.date<=d1)&panel.liq_ok&panel.target.notna()].copy()
        if tr.date.nunique()<400 or te.empty:continue
        info={'fold':fold+1,'train_start':str(tr.date.min().date()),'train_end':str(tr.date.max().date()),'last_train_label_end':str(tr.label_end.max().date()),'test_start':str(d0.date()),'test_end':str(d1.date()),'test_rows':len(te)}
        assert tr.label_end.max()<d0
        for kind in ['lightgbm','linear']:
            m,n=fit_model(kind,tr,fc,cfg)
            te[kind]=m.predict(te[fc].astype('float32'))
            info['train_rows']=n
        preds.append(te);audit.append(info);print('完成滚动测试窗',json.dumps(info,ensure_ascii=False),flush=True)
    if not preds:raise RuntimeError('历史数据不足以做滚动样本外评估')
    return pd.concat(preds),audit

def portfolio_backtest(pred,bars,bench,kind,cfg):
    """每日开盘记账，5日调仓，禁买上限/禁卖下限近似，受阻持仓继续计价。"""
    dates=list(bench.index); start=pred.date.min();end=pred.date.max()
    signal_dates=list(sorted(pred.date.unique()))[::cfg['horizon']]
    valid={pd.Timestamp(d):pred[pred.date==d] for d in signal_dates}
    frames={s:b.set_index('date') for s,b in bars.items() if s!='sh000300'}
    opens=pd.DataFrame({s:b.open for s,b in frames.items()}).reindex(dates)
    closes=pd.DataFrame({s:b.close for s,b in frames.items()}).reindex(dates)
    volume=pd.DataFrame({s:b.volume for s,b in frames.items()}).reindex(dates)
    known_volume=volume.shift(1)  # 开盘交易时不可使用尚未发生的当日全天成交量。
    # 估值允许前值延用，但交易必须有当天有效开盘价/成交量。
    marks=opens.ffill(); prevclose=closes.ffill().shift(1)
    risk=(bench.close>=bench.close.rolling(60).mean()).fillna(False)
    cash=1.;hold={}; records=[];orders=[]; lastval=1.
    ids=[i for i,d in enumerate(dates) if d>start and d<=end+pd.Timedelta(days=14)]
    if not ids:raise RuntimeError('空回测日期')
    last_signal=max(pd.Timestamp(x) for x in valid)
    final_index=min(len(dates)-1,dates.index(last_signal)+cfg['horizon']+1)
    for i in ids:
        if i>final_index:break
        d=dates[i];sd=dates[i-1];mp=marks.loc[d]
        nav=cash+sum(q*mp.get(s,0) for s,q in hold.items())
        if sd in valid:
            batch=valid[sd].sort_values(kind,ascending=False).head(cfg['top_k'])
            cap=1.0 if bool(risk.loc[sd]) else .5
            tw=min(cfg['max_position_weight'],cap/cfg['top_k'])
            targets={s:tw for s in batch.symbol}
            tradable=lambda s: pd.notna(opens.at[d,s]) and pd.notna(known_volume.at[d,s]) and known_volume.at[d,s]>0 and pd.notna(prevclose.at[d,s]) and prevclose.at[d,s]>0
            # 先卖后买；连续跌停/停牌时冻结，不能把卖出收益直接算入现金。
            for s,q in list(hold.items()):
                if not tradable(s):continue
                price=opens.at[d,s]; gap=price/prevclose.at[d,s]-1
                desired=nav*targets.get(s,0)/price
                sell=max(0,q-desired)
                if sell and gap>-.095:
                    cash+=sell*price*(1-cfg['sell_cost']);hold[s]-=sell
                    orders.append({'date':str(d.date()),'symbol':s,'side':'sell','notional':sell*price})
                    if hold[s]<1e-10:del hold[s]
            for s,w in targets.items():
                if not tradable(s):continue
                price=opens.at[d,s];gap=price/prevclose.at[d,s]-1
                if gap>=.095:continue
                buy=max(0,nav*w/price-hold.get(s,0));buy=min(buy,max(0,cash)/(price*(1+cfg['buy_cost'])))
                if buy>0:
                    cash-=buy*price*(1+cfg['buy_cost']);hold[s]=hold.get(s,0)+buy
                    orders.append({'date':str(d.date()),'symbol':s,'side':'buy','notional':buy*price})
            nav=cash+sum(q*mp[s] for s,q in hold.items())
        records.append({'date':d,'nav':nav,'cash_ratio':cash/nav if nav else 0,'positions':len(hold),'daily_return':nav/lastval-1})
        lastval=nav
    eq=pd.DataFrame(records).set_index('date')
    # 计入末日假设清算的卖出成本，不宣称末日一定可实际清算。
    if len(eq):eq.iloc[-1,eq.columns.get_loc('nav')]-=(eq.iloc[-1].nav-cash)*cfg['sell_cost']
    eq['daily_return']=eq.nav.pct_change().fillna(eq.nav.iloc[0]-1)
    bm=bench.open.reindex(eq.index);eq['csi300']=bm/bm.iloc[0]
    matched=marks.pct_change(fill_method=None).mean(axis=1).reindex(eq.index).fillna(0)
    if len(matched):matched.iloc[0]=0
    eq['pool_equal_weight']=(1+matched).cumprod()
    total=float(eq.nav.iloc[-1]-1); n=len(eq)
    dd=float((eq.nav/eq.nav.cummax()-1).min())
    std=eq.daily_return.std();sh=float(eq.daily_return.mean()/std*np.sqrt(252)) if std>0 else 0.
    ics=pred.groupby('date').apply(lambda g:g[kind].corr(g.forward_ret,method='spearman'),include_groups=False).dropna()
    metrics={'oos_days':n,'start':str(eq.index.min().date()),'end':str(eq.index.max().date()),'net_total_return':total,'annualized_return':float((1+total)**(252/n)-1),'max_drawdown':dd,'sharpe_no_riskfree':sh,'csi300_return':float(eq.csi300.iloc[-1]-1),'pool_equal_weight_return':float(eq.pool_equal_weight.iloc[-1]-1),'excess_vs_csi300':float(eq.nav.iloc[-1]-eq.csi300.iloc[-1]),'excess_vs_pool':float(eq.nav.iloc[-1]-eq.pool_equal_weight.iloc[-1]),'mean_rank_ic':float(ics.mean()),'ic_positive_fraction':float((ics>0).mean()),'orders':len(orders),'costs':{'buy':cfg['buy_cost'],'sell':cfg['sell_cost']},'execution_approximation':'复权价开盘记账；9.5%阈值近似涨跌停；无历史ST/精确涨停价/逐笔排队/100股整手和最低5元佣金，不能视为可实现收益'}
    return metrics,eq,orders

def train_all(universe,bars,cfg):
    out=ROOT/'reports';out.mkdir(exist_ok=True)
    panel,fc,bench=prepare(universe,bars,cfg)
    print('样本准备',len(panel),'特征',len(fc),'日期',panel.date.min(),panel.date.max(),flush=True)
    pred,audit=walkforward(panel,fc,cfg)
    metrics={}
    for kind in ['lightgbm','linear']:
        m,eq,orders=portfolio_backtest(pred,bars,bench,kind,cfg)
        metrics[kind]=m;eq.to_csv(out/f'oos_equity_{kind}.csv');pd.DataFrame(orders).to_csv(out/f'oos_orders_{kind}.csv',index=False)
    lm=metrics['lightgbm']; baseline=metrics['linear']
    reasons=[]
    if cfg.get('research_partial_data',False):reasons.append('免费历史数据覆盖不完整：仅研究子样本，禁止产生交易指令')
    if lm['oos_days']<cfg['minimum_oos_days']:reasons.append('样本外交易日不足')
    if lm['excess_vs_csi300']<=0:reasons.append('扣费后未跑赢沪深300')
    if lm['excess_vs_pool']<=0:reasons.append('扣费后未跑赢当前股票池等权基准')
    if lm['mean_rank_ic']<=0:reasons.append('样本外平均RankIC非正')
    if lm['net_total_return']<baseline['net_total_return']:reasons.append('未跑赢线性多因子基线')
    gate={'statistical_gate_passed':not reasons,'blocking_reasons':reasons,'execution_mode':'paper_only','live_trading_approved':False,'qualification':'即使统计门槛通过，仍因当前成分幸存者偏差、非PIT复权和成交模拟近似，必须先前向模拟；未验证实盘有效性'}
    last=bench.index.max();train=panel[(panel.label_end<last)&panel.target.notna()]
    recent_dates=sorted(train.date.unique())[-756:]
    train=train[train.date.isin(recent_dates)]
    model,n=fit_model('lightgbm',train,fc,cfg)
    modeldir=ROOT/'models';modeldir.mkdir(exist_ok=True)
    model.booster_.save_model(str(modeldir/'lightgbm.txt'))
    bundle={'model':model,'features':fc,'feature_version':FEATURE_VERSION,'trained_asof':str(last.date()),'last_label_end':str(train.label_end.max().date()),'gate':gate,'config':cfg}
    joblib.dump(bundle,modeldir/'bundle.joblib')
    latest=panel[(panel.date==last)&panel.liq_ok].copy()
    latest['score']=model.predict(latest[fc].astype('float32'))
    latest['rank_pct']=latest.score.rank(pct=True)*100
    latest=latest.sort_values('score',ascending=False)
    latest[['date','symbol','score','rank_pct','close','turnover_proxy','atr14']].to_csv(out/'latest_ranking.csv',index=False)
    result={'model':'LightGBM 3.3.5','trained_asof':str(last.date()),'train_rows':n,'features':len(fc),'feature_version':FEATURE_VERSION,'scoring':'未来5交易日开盘到开盘收益的横截面排序分；不是上涨概率或预测收益率','folds':audit,'metrics':metrics,'gate':gate,'benchmark_above_ma60':bool(bench.close.iloc[-1]>=bench.close.rolling(60).mean().iloc[-1]),'limitations':['当前股票池包含存活者偏差且按当前市值选样','后复权供应商算法仍可能修订，非PIT数据库；前复权初测已因价格失真作废','历史ST和精确涨跌停规则未完整重建','无财务质量与行业中性，非完整Alpha158','模拟成本未包含精确最低佣金和整手约束','当前股票池等权基准为每日再平衡毛收益']}
    (out/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    pred[['date','symbol','forward_ret','lightgbm','linear']].to_csv(out/'oos_predictions.csv',index=False)
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    return result
