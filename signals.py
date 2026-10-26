"""只读信号报告：免费实时报价门控，不连接账户、不下单。"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import json,math,html
from pathlib import Path
import pandas as pd
from data_sources import ROOT,quotes,is_main,safe_name
CN=ZoneInfo('Asia/Shanghai')

def evaluate_quote(q,now=None,max_age=180):
    now=now or datetime.now(CN);reasons=[]
    if not q:return {'market_ok':False,'buy_ok':False,'sell_ok':False,'reasons':['实时行情缺失']}
    if not is_main(q.get('symbol','')):reasons.append('不在沪深主板')
    if not safe_name(q.get('name','')):reasons.append('风险警示或新股名称')
    try:ts=datetime.strptime(q['timestamp'],'%Y%m%d%H%M%S').replace(tzinfo=CN)
    except Exception:ts=None;reasons.append('行情时间戳无效')
    minute=now.hour*60+now.minute
    continuous=now.weekday()<5 and ((9*60+30<=minute<=11*60+30)or(13*60<=minute<14*60+57))
    if not continuous:reasons.append('非连续竞价时段，或已进入收盘集合竞价')
    if ts is not None:
        age=(now-ts).total_seconds()
        if age>max_age or age< -30:reasons.append('行情过期或时钟不一致')
    else:age=None
    price=q.get('price')or 0
    if price<=0 or (q.get('open')or 0)<=0 or (q.get('volume_lots')or 0)<=0:reasons.append('停牌或无有效成交')
    up=q.get('limit_up')or 0;down=q.get('limit_down')or 0
    if up<=0 or down<=0:reasons.append('缺少有效涨跌停价')
    buyblock=[];sellblock=[]
    if price>=up-.01:buyblock.append('接近涨停，不追买')
    if down>0 and price<=down+.01:sellblock.append('接近跌停，可能无法卖出')
    if (q.get('ask1')or 0)<=0:buyblock.append('无卖一报价')
    if (q.get('bid1')or 0)<=0:sellblock.append('无买一报价')
    return {'market_ok':not reasons,'buy_ok':not reasons and not buyblock,'sell_ok':not reasons and not sellblock,'reasons':reasons+buyblock+sellblock,'age_seconds':age}

def run_signals():
    out=ROOT/'reports';v=json.loads((out/'validation.json').read_text());cfg=json.loads((ROOT/'config.json').read_text())
    rank=pd.read_csv(out/'latest_ranking.csv');u=pd.read_csv(ROOT/'data/universe_selected.csv');names=dict(zip(u.symbol,u.name))
    p=ROOT/'positions.csv';positions=pd.read_csv(p) if p.exists() else pd.DataFrame(columns=['symbol','shares','average_cost','buy_date'])
    positions=positions[pd.to_numeric(positions.shares,errors='coerce').fillna(0)>0]
    watch=list(dict.fromkeys(rank.head(30).symbol.tolist()+positions.symbol.tolist()+['sh000300']))
    q=quotes(watch);now=datetime.now(CN);rows=[]
    asof=v.get('signal_asof',v['trained_asof'])
    signaldate=pd.Timestamp(asof).date();validdate=False
    # 日频信号仅供下一交易日预检查；没有交易所日历时，不跨多个工作日延用。
    expected=signaldate+timedelta(days=1)
    while expected.weekday()>4:expected+=timedelta(days=1)
    if now.date()==signaldate:validdate=True;stage='收盘候选（须下一交易日重新核对）'
    elif now.date()==expected:validdate=True;stage='下一交易日观察'
    else:stage='历史信号，不可作为当日交易依据'
    riskcap=1.0 if v['benchmark_above_ma60'] else .5
    holding={str(r.symbol):r for r in positions.itertuples()}
    ranks={r.symbol:r for r in rank.itertuples()};allsyms=list(dict.fromkeys(rank.head(20).symbol.tolist()+list(holding)))
    for sym in allsyms:
        r=ranks.get(sym);quote=q.get(sym);check=evaluate_quote(quote,now,cfg['max_quote_age_seconds']);owned=sym in holding
        score=float(r.score)if r is not None else None;pct=float(r.rank_pct)if r is not None else None
        drift=(quote['price']/quote['prev_close']-1)if quote and (quote.get('prev_close')or 0)>0 else None
        why=list(check['reasons']);top=sym in rank.head(20).symbol.tolist()
        if not validdate:why.append('信号日期已失效')
        if not v['gate']['statistical_gate_passed']:why.append('样本外统计门槛未通过')
        why.append('仅模拟研究：实盘资格未批准')
        if owned:
            pos=holding[sym];solday=str(pos.buy_date)
            if solday>=now.date().isoformat():action='持有观察（T+1禁止当日卖出）'
            elif r is None or pct<70:action='模拟退出候选' if check['sell_ok']and validdate else '退出观察，暂不可执行'
            else:action='模拟继续持有'
        elif top:
            action='模拟买入候选' if check['buy_ok']and validdate else '候选观察，暂不买入'
            if drift is not None and abs(drift)>.03:action='价格偏离过大，暂不追单';why.append('较昨收偏离超过3%')
        else:action='暂不操作'
        if now.date()==signaldate and not owned:action='收盘研究候选，等待次日复核'
        if not v['gate']['statistical_gate_passed']:
            action='仅观察：模型未通过验证，不提供买卖指令'
        rows.append({'symbol':sym,'name':quote.get('name',names.get(sym,sym))if quote else names.get(sym,sym),'signal_date':asof,'rank_percentile':round(pct,2)if pct is not None else None,'model_score':score,'latest_price':quote.get('price')if quote else None,'quote_time':quote.get('timestamp')if quote else None,'paper_target_weight':min(cfg['max_position_weight'],riskcap/cfg['top_k']) if top and v['gate']['statistical_gate_passed'] else 0,'action':action,'live_order_allowed':False,'notes':'；'.join(why)})
    result={'generated_at':now.isoformat(),'signal_date':asof,'stage':stage,'execution_mode':'paper_only','model_gate':v['gate'],'benchmark_risk_cap':riskcap,'positions_provided':len(holding),'rows':rows,'warning':'非自动交易；排名不是胜率，目标权重仅为模拟上限；未知持仓时不输出真实卖出指令。未重建PIT股票池，不宣称实盘有效。'}
    (out/'signals.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
    pd.DataFrame(rows).to_csv(out/'signals.csv',index=False,encoding='utf-8-sig')
    stamp=now.strftime('%Y%m%d_%H%M%S');arc=out/'snapshots';arc.mkdir(exist_ok=True)
    (arc/f'{stamp}.json').write_text(json.dumps({'quotes':q,'signals':result},ensure_ascii=False,indent=2))
    render(result,v,out)
    print(json.dumps({'generated_at':result['generated_at'],'stage':stage,'count':len(rows),'statistical_gate':v['gate'],'report':str(out/'dashboard.html')},ensure_ascii=False,indent=2))
    return result

def render(result,v,out):
    esc=lambda x:html.escape(str(x))
    m=v['metrics']['lightgbm'];pct=lambda x:f'{x*100:.2f}%'
    coverage=v.get('data_status',{})
    coverage_text=f"计划600只；本次有效训练{coverage.get('actual_stocks','见数据审计')}只；历史状态{coverage.get('status','见数据审计')}"
    md=['# 沪深主板量化信号报告','',f"生成时间：{result['generated_at']}",f"模型信号日：{result['signal_date']}；{result['stage']}",'','> 仅模拟研究，不自动下单；当前成分幸存者偏差与成交近似未消除。','',f"覆盖：{coverage_text}；66个因果量价特征；5交易日预测周期。",'', '## 样本外验证',f"- 区间：{m['start']} 至 {m['end']}，{m['oos_days']}个交易日",f"- 扣费累计收益：{pct(m['net_total_return'])}",f"- 最大回撤：{pct(m['max_drawdown'])}",f"- 沪深300同期收益：{pct(m['csi300_return'])}",f"- 当前股票池等权毛收益：{pct(m['pool_equal_weight_return'])}",f"- 日均RankIC：{m['mean_rank_ic']:.4f}",f"- 统计门槛：{'通过（仍仅模拟）'if v['gate']['statistical_gate_passed']else'未通过'}",f"- 阻断原因：{'；'.join(v['gate']['blocking_reasons']) or '实盘仍未批准，须前向模拟验证'}",'', '## 研究观察名单','|代码|名称|排名百分位|参考报价|行情时间|模拟指示|','|---|---|---:|---:|---|---|']
    for r in result['rows']:md.append(f"|{r['symbol']}|{r['name']}|{r['rank_percentile']}|{r['latest_price']}|{r['quote_time']}|{r['action']}|")
    md+=['','## 对照模型（相同交易规则与成本）',f"- Ridge线性多因子累计模拟收益：{pct(v['metrics']['linear']['net_total_return'])}",f"- Ridge线性多因子最大回撤：{pct(v['metrics']['linear']['max_drawdown'])}",'- 线性基线更好不等于实盘有效；同样存在数据覆盖、幸存者和成交近似局限。']
    md+=['','## 风控规则','- 只做多、不融资，模拟最多20只，单只最高5%。','- 沪深300低于60日均线时，模拟总仓位上限降至50%。','- 观察池未提供行业历史标签，不能宣称行业中性。','- 报价过期、缺失、非连续竞价、停牌、涨跌停等状态禁止相应模拟执行。','- 买入后遵守T+1；真实持仓请填positions.csv。','- 没有交易所节假日日历，不能在假期自动判断交易日；需以新鲜成交与日期复核。','- 量价模型不是长期价值评估，也不是上涨概率。','', '## 验证局限']+[f'- {x}'for x in v['limitations']]
    (out/'latest_report.md').write_text('\n'.join(md))
    cards=f"<div class='cards'><div>样本外扣费收益<b>{pct(m['net_total_return'])}</b></div><div>最大回撤<b>{pct(m['max_drawdown'])}</b></div><div>平均RankIC<b>{m['mean_rank_ic']:.4f}</b></div></div>"
    trs=''.join('<tr>'+''.join(f'<td>{esc(r[k])}</td>' for k in ['symbol','name','rank_percentile','latest_price','action'])+'</tr>'for r in result['rows'])
    body=f"<h1>沪深主板 · 量化研究信号</h1><p>{esc(result['generated_at'])}</p><div class='warning'>仅模拟观察 · 不自动下单 · 实盘有效性未验证<br>{esc(result['stage'])}</div>{cards}<h2>信号日 {esc(result['signal_date'])}</h2><p>沪深主板｜排除创业板、科创板、北交所与ST｜LightGBM + 66量价特征</p><p>统计门槛：{esc('通过但仍仅模拟'if v['gate']['statistical_gate_passed']else'未通过')}；{esc('；'.join(v['gate']['blocking_reasons']))}</p><p>线性多因子对照累计模拟收益 {pct(v['metrics']['linear']['net_total_return'])}，最大回撤 {pct(v['metrics']['linear']['max_drawdown'])}；数据同样不完整，不代表实盘有效。</p><p>{esc(coverage_text)}</p><p>以下报价只是生成时快照，页面不会自动刷新。</p><div class='table'><table><thead><tr><th>代码</th><th>名称</th><th>排名百分位</th><th>报价</th><th>模拟指示</th></tr></thead><tbody>{trs}</tbody></table></div><h2>重要限制</h2><ul>"+''.join(f'<li>{esc(x)}</li>'for x in v['limitations'])+'</ul><p>详见同目录 latest_report.md、validation.json 和 signals.csv。</p>'
    css='body{font:15px/1.65 system-ui;margin:0;padding:24px;background:#0c1423;color:#e5edf8;max-width:1100px}h1{font-size:25px}h2{font-size:20px}.warning{padding:16px;border:1px solid #e0a440;border-radius:12px;background:#352b18;color:#ffe2a2}.cards{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}.cards div{background:#18253a;border-radius:12px;padding:15px;min-width:130px}.cards b{display:block;font-size:24px}.table{overflow-x:auto}table{border-collapse:collapse;width:100%;white-space:nowrap}td,th{border-bottom:1px solid #314057;padding:12px;text-align:left}th{color:#8fc4ff}'
    (out/'dashboard.html').write_text(f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>沪深主板量化研究信号</title><style>{css}</style>{body}</html>')

if __name__=='__main__':run_signals()
