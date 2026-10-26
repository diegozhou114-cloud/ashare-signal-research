"""v3模型管线：使用新浪原始OHLC乘历史HFQ因子，执行由execution_v3负责。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','1')
import json,warnings
from pathlib import Path
import numpy as np,pandas as pd,joblib
from lightgbm import LGBMRegressor
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from feature_engine import make_features,FEATURE_VERSION
from execution_v3 import simulate
from data_v3 import D,ROOT
warnings.filterwarnings('ignore',category=FutureWarning)

def model(kind,cfg):
 if kind=='lightgbm':return LGBMRegressor(n_estimators=100,num_leaves=15,max_depth=5,learning_rate=.04,min_child_samples=180,reg_lambda=20,subsample=.8,subsample_freq=1,colsample_bytree=.8,n_jobs=1,random_state=cfg['seed'],verbosity=-1)
 return make_pipeline(SimpleImputer(strategy='median',add_indicator=True),StandardScaler(),Ridge(alpha=1000))

def prepare(u,bars,cfg,exclude=set()):
 bench=bars['sh000300'].set_index('date').sort_index();pieces=[];fc=None
 for row in u.itertuples():
  s=row.symbol
  if s not in bars or s in exclude:continue
  b=bars[s].sort_values('date').reset_index(drop=True);x=make_features(b);fc=x.columns.tolist()
  x['symbol']=s;x['date']=b.date;x['close']=b.close;x['open']=b.open;x['volume']=b.volume;x['amount']=b.amount
  x['turnover_proxy']=b.amount.rolling(20).mean();x['age']=np.arange(len(b))
  cal=pd.Series(bench.index,index=bench.index);aligned=b.set_index('date').open.reindex(bench.index)
  fut=aligned.shift(-1-cfg['horizon'])/aligned.shift(-1)-1
  x['entry_date']=b.date.map(cal.shift(-1));x['label_end']=b.date.map(cal.shift(-1-cfg['horizon']));x['forward_ret']=b.date.map(fut)
  x['liq_ok']=(x.turnover_proxy>=cfg['min_daily_turnover_cny'])&(x.age>=250)&(b.volume>0)
  pieces.append(x)
 panel=pd.concat(pieces,ignore_index=True).sort_values(['date','symbol'])
 br=bench.open.shift(-1-cfg['horizon'])/bench.open.shift(-1)-1
 panel['bench_ret']=panel.date.map(br);panel['excess']=panel.forward_ret-panel.bench_ret
 panel['target']=panel.groupby('date').excess.rank(pct=True)-.5;panel.loc[panel.excess.isna(),'target']=np.nan
 return panel[panel.date.isin(bench.index)],fc,bench

def fit(kind,p,fc,cfg):
 p=p[p.liq_ok&p.target.notna()];m=model(kind,cfg);m.fit(p[fc].astype('float32'),p.target);return m,len(p)

def walk(panel,fc,cfg):
 ds=np.array(sorted(panel.loc[panel.target.notna(),'date'].unique()));start=max(600,len(ds)-378);out=[];audit=[]
 for fold,a in enumerate(range(start,len(ds),126),1):
  d0=pd.Timestamp(ds[a]);d1=pd.Timestamp(ds[min(a+125,len(ds)-1)])
  tr=panel[(panel.date<d0)&(panel.label_end<d0)];tr=tr[tr.date.isin(sorted(tr.date.unique())[-756:])]
  te=panel[(panel.date>=d0)&(panel.date<=d1)&panel.liq_ok&panel.target.notna()].copy()
  if tr.date.nunique()<400 or te.empty:continue
  assert tr.label_end.max()<d0
  info={'fold':fold,'train_start':str(tr.date.min().date()),'train_end':str(tr.date.max().date()),'last_train_label_end':str(tr.label_end.max().date()),'test_start':str(d0.date()),'test_end':str(d1.date()),'test_rows':len(te)}
  for k in ['lightgbm','linear']:
   m,n=fit(k,tr,fc,cfg);te[k]=m.predict(te[fc].astype('float32'));info['train_rows']=n
  out.append(te);audit.append(info);print('v3滚动窗',json.dumps(info,ensure_ascii=False),flush=True)
 return pd.concat(out,ignore_index=True),audit

def run(cfg):
 out=ROOT/'reports_v3';out.mkdir(exist_ok=True);u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});cov=json.loads((D/'coverage.json').read_text());quality=json.loads((out/'data_quality.json').read_text())
 if not cov['history_gate'] or cov['downloaded_stocks']<len(u):raise RuntimeError('v3历史未全覆盖，停止训练')
 exclude=set(quality.get('unexplained_seasoned_return_symbols',[]))
 bars={};meta=[]
 for p in (D/'bars').glob('*.csv'):
  b=pd.read_csv(p,parse_dates=['date']);
  if len(b)>=cfg['minimum_history']:bars[p.stem]=b
 if 'sh000300'not in bars:raise RuntimeError('缺少基准')
 eligible=[s for s in u.symbol if s in bars and s not in exclude and len(bars[s])>=cfg['minimum_history']]
 uu=u[u.symbol.isin(eligible)].copy();print('v3训练池',len(uu),'剔除异常',sorted(exclude),flush=True)
 panel,fc,bench=prepare(uu,bars,cfg);print('v3样本',len(panel),'特征',len(fc),'日期',panel.date.min(),panel.date.max(),flush=True)
 pred,folds=walk(panel,fc,cfg);metrics={}
 exec_cfg={'initial_cash':1000000.,'rebalance_every':cfg['horizon'],'top_k':cfg['top_k'],'weighting':'topscore','gross_exposure':1.,'max_position_weight':cfg['max_position_weight'],'max_participation':.01,'slippage_bps':5.,'commission_rate':.0003,'min_commission':5.,'transfer_rate':.00001,'lot_size':100}
 exec_bars={s:bars[s] for s in sorted(set(pred.symbol))}
 for kind in ['lightgbm','linear']:
  m,e,o=simulate(pred[['date','symbol',kind]].rename(columns={kind:'score'}),exec_bars,bench.index[bench.index>=pred.date.min()],'score',exec_cfg)
  metrics[kind]=m['strategy'];metrics[kind]['benchmark_same_cost']=m['benchmark'];e.to_csv(out/f'equity_{kind}.csv',index=False);o.to_csv(out/f'orders_{kind}.csv',index=False)
 lm=metrics['lightgbm'];lin=metrics['linear'];reasons=[]
 if len(eligible)<len(u)*.98:reasons.append('异常/历史不足导致有效池少于计划98%')
 if not quality.get('data_gate',False):reasons.append('数据质量门槛未通过')
 if lm['cumulative_return']<=metrics['lightgbm']['benchmark_same_cost']['cumulative_return']:reasons.append('未跑赢同成本等权候选基准')
 if lm['cumulative_return']<lin['cumulative_return']:reasons.append('未跑赢线性多因子基线')
 ics={k:float(pred.groupby('date').apply(lambda g:g[k].corr(g.forward_ret,method='spearman'),include_groups=False).dropna().mean())for k in ['lightgbm','linear']}
 if ics['lightgbm']<=0:reasons.append('样本外平均RankIC非正')
 gate={'statistical_gate_passed':not reasons,'live_trading_approved':False,'execution_mode':'paper_only','blocking_reasons':reasons,'qualification':'即使统计门槛通过，仍需PIT成分、历史ST和前向验证；本项目不自动下单'}
 last=bench.index.max();tr=panel[(panel.label_end<last)&panel.target.notna()];tr=tr[tr.date.isin(sorted(tr.date.unique())[-756:])];final,n=fit('lightgbm',tr,fc,cfg);md=ROOT/'models_v3';md.mkdir(exist_ok=True);joblib.dump({'model':final,'features':fc,'feature_version':FEATURE_VERSION,'trained_asof':str(last.date()),'gate':gate,'config':cfg},md/'bundle.joblib')
 final.booster_.save_model(str(md/'lightgbm.txt'));latest=panel[(panel.date==last)&panel.liq_ok].copy();latest['score']=final.predict(latest[fc].astype('float32'));latest['rank_pct']=latest.score.rank(pct=True)*100;latest.sort_values('score',ascending=False)[['date','symbol','score','rank_pct','close','turnover_proxy','atr14']].to_csv(out/'latest_ranking.csv',index=False)
 result={'version':'v3','model':'LightGBM 3.3.5','trained_asof':str(last.date()),'train_rows':n,'features':len(fc),'feature_version':FEATURE_VERSION,'universe_planned':len(u),'universe_eligible':len(eligible),'excluded_quality':sorted(exclude),'data_status':{'history_gate':cov['history_gate'],'pit_history_complete':False,'source':'Sina raw OHLC x HFQ factor','amount':'conservative raw low*shares lower bound, not actual turnover','cutoff':cov['cutoff']},'folds':folds,'metrics':metrics,'mean_rank_ic':ics,'gate':gate,'limitations':['当前冻结股票池不是历史PIT成分','历史ST状态未取得，未知状态大跳空按保守4.8%阻断','复权用供应商历史因子并以合成总回报股数记账，不是实际分红到账','免费原始日线不含真实成交额，流动性容量用最低价×股数下界','无逐笔成交/集合竞价/排队与真实账户结算','现行信号仍仅研究，不得直接委托']}
 (out/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False));pred[['date','symbol','forward_ret','lightgbm','linear']].to_csv(out/'oos_predictions.csv',index=False)
 (out/'universe_used.csv').write_text(uu.to_csv(index=False));print(json.dumps(result,ensure_ascii=False,indent=2));return result
if __name__=='__main__':
 cfg=json.loads((ROOT/'config.json').read_text());cfg.update({'research_partial_data':False,'min_daily_turnover_cny':30000000});run(cfg)
