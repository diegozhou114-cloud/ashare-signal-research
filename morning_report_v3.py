"""交易日上午报告：只使用上一交易日已完成数据，生成研究候选，不提交订单。"""
import json,html
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd
from calendar_v3 import is_session,previous_session
from data_v3 import ROOT,D
CN=ZoneInfo('Asia/Shanghai')

def report():
    now=datetime.now(CN);out=ROOT/'reports_v3';out.mkdir(exist_ok=True)
    result={'generated_at':now.isoformat(),'status':'BLOCKED','is_trading_day':False,'recommendations':[],'warning':'仅研究观察，不构成个性化投资建议，不自动下单。'}
    try:
        today=pd.Timestamp(now.date())
        trading=is_session(today)
        result['is_trading_day']=bool(trading)
        if not trading:
            result.update({'status':'NON_TRADING_DAY','message':'今天不是已知A股交易日，不生成机会名单。'})
            (out/'morning_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
            (out/'morning_report.md').write_text(f"# A股主板早间研究\n\n生成时间：{now.isoformat()}\n\n**今天不是已知交易日，不生成交易建议。**\n")
            return result
        v=json.loads((out/'validation.json').read_text());daily=json.loads((out/'daily_status.json').read_text()) if (out/'daily_status.json').exists() else {}
        rank=pd.read_csv(out/'latest_ranking.csv');u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});names=dict(zip(u.symbol,u.name))
        asof=pd.Timestamp(rank.date.max()).normalize();prev=previous_session(today)
        if daily.get('status') not in ('OK_PAPER_ONLY','OK') or str(daily.get('asof'))!=str(prev.date()):
            result.update({'status':'BLOCKED_STALE_DATA','message':f"早盘数据状态{daily.get('status')}或日期{daily.get('asof')}不是上一交易日{prev.date()}，不生成机会名单。",'asof':daily.get('asof'),'expected':str(prev.date())})
            (out/'morning_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));return result
        if asof!=prev:
            result.update({'status':'BLOCKED_STALE_DATA','message':f'最新评分日期{asof.date()}不是上一交易日{prev.date()}，不生成机会名单。','asof':str(asof.date()),'expected':str(prev.date())})
            (out/'morning_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));return result
        gate=v.get('gate',{});coverage=v.get('data_status',{});gate_ok=bool(gate.get('statistical_gate_passed')) and bool(gate.get('live_trading_approved'))
        # 候选来自上一交易日收盘后冻结模型排名；不使用今日价格、今日成交量或未来信息。
        rows=[]
        for x in rank.head(10).itertuples():
            s=str(x.symbol);p=D/'bars'/f'{s}.csv'
            if not p.exists():continue
            b=pd.read_csv(p,parse_dates=['date']).sort_values('date');b=b[b.date<=asof]
            if b.empty or b.date.iloc[-1]!=asof:continue
            ret1=float(b.close.iloc[-1]/b.close.iloc[-2]-1) if len(b)>=2 else None
            ret5=float(b.close.iloc[-1]/b.close.iloc[-6]-1) if len(b)>=6 else None
            atr=float(x.atr14) if pd.notna(x.atr14) else None
            flags=[]
            if ret1 is not None and ret1>0.05:flags.append('上一交易日涨幅较大，避免追高')
            if atr is not None and atr>0.08:flags.append('波动率较高，控制风险')
            if float(x.turnover_proxy)<30000000:flags.append('流动性下界偏低')
            action='条件观察：模型门槛通过后才可评估买入' if gate_ok else '研究候选：模型未通过门槛，不下单'
            rows.append({'symbol':s,'name':names.get(s,s),'rank_pct':round(float(x.rank_pct),2),'score':round(float(x.score),6),'asof':str(asof.date()),'adjusted_close':round(float(x.close),4),'ret_1':round(ret1,4)if ret1 is not None else None,'ret_5':round(ret5,4)if ret5 is not None else None,'atr14':round(atr,4)if atr is not None else None,'action':action,'risk_flags':flags})
        result.update({'status':'OK_RESEARCH_ONLY','asof':str(asof.date()),'expected_execution_date':str(today.date()),'gate':gate,'coverage':coverage,'daily_status':daily,'recommendations':rows,'market_context':{'csi300_above_ma60':v.get('benchmark_above_ma60'),'theoretical_risk_cap':0 if not gate_ok else ('100%' if v.get('benchmark_above_ma60') else '50%')},'warning':'名单是上一交易日收盘数据产生的模型研究候选，不是胜率、目标收益或保证盈利；没有你的持仓、资金和风险承受能力，不能生成个性化仓位。'})
        lines=['# A股主板早间研究建议','',f'生成时间：{now.isoformat()}',f'分析基准：上一交易日 {asof.date()}；今日交易日 {today.date()}','',f"模型状态：{'通过统计门槛但仍需人工复核' if gate_ok else '未通过门槛，全部仅观察'}",f"数据覆盖：{coverage.get('history_gate')}；训练有效股票：{v.get('universe_eligible','未知')}",'','> 只使用上一交易日已完成数据；不使用今日未完成行情；不自动下单。','', '## 研究候选','|排名|代码|名称|模型分数|上一日收益|5日收益|ATR14|建议|','|---:|---|---|---:|---:|---:|---:|---|']
        for i,r in enumerate(rows,1):lines.append(f"|{i}|{r['symbol']}|{r['name']}|{r['score']}|{r['ret_1']}|{r['ret_5']}|{r['atr14']}|{r['action']}|")
        lines+=['','## 风险提示','- 排名不是上涨概率，也不是预测收益率。','- 当前模型未通过线性基线门槛时，不生成买入/卖出指令。','- 上一日涨幅过大或ATR较高的股票不追高；需自行核对开盘价、涨跌停和流动性。','- 未提供真实持仓和资金，因此不输出卖出或具体股数。','- 当前冻结股票池不是历史PIT成分，历史ST状态和真实成交额仍不完整。']
        (out/'morning_report.md').write_text('\n'.join(lines))
        trs=''.join(f"<tr><td>{i}</td><td>{html.escape(r['symbol'])}</td><td>{html.escape(r['name'])}</td><td>{r['score']}</td><td>{r['ret_1']}</td><td>{r['ret_5']}</td><td>{html.escape(r['action'])}</td></tr>"for i,r in enumerate(rows,1))
        body=f"<h1>A股主板早间研究建议</h1><p>生成：{now.isoformat()}｜基准日：{asof.date()}</p><div class='warn'>模型未通过门槛时仅观察，不下单；本页不是个性化投资建议。</div><p>覆盖：{coverage.get('history_gate')}｜有效训练股票：{v.get('universe_eligible','未知')}</p><table><tr><th>#</th><th>代码</th><th>名称</th><th>分数</th><th>1日</th><th>5日</th><th>建议</th></tr>{trs}</table><p>所有分析只使用上一交易日已完成数据。</p><style>body{{font:15px system-ui;max-width:1000px;margin:20px;background:#0d1625;color:#e8eef8}}.warn{{padding:14px;background:#3d3017;border:1px solid #d5a33c;border-radius:10px}}table{{border-collapse:collapse;width:100%;margin-top:18px}}td,th{{padding:10px;border-bottom:1px solid #33445d;text-align:left}}</style>"
        (out/'morning_dashboard.html').write_text('<meta name="viewport" content="width=device-width,initial-scale=1">'+body)
        (out/'morning_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));return result
    except Exception as e:
        result.update({'status':'ERROR_BLOCKED','message':str(e)})
        (out/'morning_report.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));return result
if __name__=='__main__':print(json.dumps(report(),ensure_ascii=False,indent=2))
