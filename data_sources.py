"""免费行情适配。只读网页接口；失败时不以旧数据冒充实时数据。"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
import re, json, hashlib
import requests
import pandas as pd
ROOT=Path(__file__).resolve().parent
CN=ZoneInfo('Asia/Shanghai')
HEADERS={'User-Agent':'Mozilla/5.0','Referer':'https://gu.qq.com/'}

def fetch(url,params=None):
    err=None
    for _ in range(2):
        try:
            r=requests.get(url,params=params,headers=HEADERS,timeout=(5,18)); r.raise_for_status(); return r
        except Exception as e: err=e
    raise RuntimeError(str(err))

def is_main(symbol):
    return bool(re.fullmatch(r'(sh60[0135]\d{3}|sz00[0123]\d{3})',str(symbol)))

def safe_name(name):
    return not any(x in str(name).upper() for x in ['ST','退','N','C'])

def universe(limit=600,refresh=False):
    p=ROOT/'data/universe_all.csv'; p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists() and not refresh:
        df=pd.read_csv(p,dtype={'code':str,'symbol':str})
    else:
        url='https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeData'
        def page(n):
            j=fetch(url,{'page':n,'num':80,'sort':'symbol','asc':1,'node':'hs_a','symbol':'','_s_r_a':'page'}).json()
            if not isinstance(j,list): raise ValueError('股票列表响应不是数组')
            return j
        # 按证券代码顺序分页，避免按实时涨跌/成交额排序造成跨页跳动。
        count=fetch('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center.getHQNodeStockCount',{'node':'hs_a'}).text
        n=int(re.search(r'\d+',count).group()); rows=[]
        with ThreadPoolExecutor(4) as pool:
            for xs in pool.map(page,range(1,(n+79)//80+1)): rows.extend(xs)
        df=pd.DataFrame(rows).drop_duplicates('symbol')
        if len(df)<n*.96: raise ValueError(f'股票列表不完整 {len(df)}/{n}')
        df.to_csv(p,index=False)
    df=df[df.symbol.map(is_main)&df.name.map(safe_name)].copy()
    df['mktcap']=pd.to_numeric(df.mktcap,errors='coerce')
    df=df.sort_values('mktcap',ascending=False).head(limit).reset_index(drop=True)
    df.to_csv(ROOT/'data/universe_selected.csv',index=False)
    return df

def history(symbol,bars=1500,refresh=False):
    p=ROOT/f'data/bars_hfq/{symbol}.csv'; p.parent.mkdir(parents=True,exist_ok=True)
    if p.exists() and not refresh: return pd.read_csv(p,parse_dates=['date'])
    secid=('1.'if symbol.startswith('sh')else'0.')+symbol[2:]
    params={'secid':secid,'klt':101,'fqt':2,'beg':'20180101','end':datetime.now(CN).strftime('%Y%m%d'),'lmt':bars+50,'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61'}
    data=fetch('https://push2his.eastmoney.com/api/qt/stock/kline/get',params).json().get('data')
    if not data or not data.get('klines'):raise ValueError('东方财富后复权历史为空')
    rows=[r.split(',')for r in data['klines']]
    df=pd.DataFrame(rows,columns=['date','open','close','high','low','volume','amount','amplitude','change_pct','change','turnover_pct']).tail(bars).copy()
    df['date']=pd.to_datetime(df.date)
    for col in ['open','close','high','low','volume','amount','change_pct']:df[col]=pd.to_numeric(df[col],errors='coerce')
    df=df.dropna(subset=['open','close','high','low','volume']).query('open>0 and close>0 and high>0 and low>0').drop_duplicates('date').sort_values('date').reset_index(drop=True)
    # 当天日线在收盘后15:10之前仍视为未完成，绝不喂给日频模型。
    now=datetime.now(CN)
    cutoff=pd.Timestamp(now.date())
    if now.hour*60+now.minute<15*60+10: df=df[df.date<cutoff]
    else:df=df[df.date<=cutoff]
    df.to_csv(p,index=False)
    return df

def quotes(symbols):
    out={}
    for start in range(0,len(symbols),60):
        try:
            text=fetch('https://qt.gtimg.cn/q='+','.join(symbols[start:start+60])).content.decode('gbk',errors='replace')
        except Exception:
            continue  # 缺失报价由上层标为不可交易，绝不沿用旧价。
        for sym,body in re.findall(r'v_(\w+)="([^"]*)"',text):
            f=body.split('~')
            if len(f)<50:continue
            def num(i):
                try:return float(f[i])
                except (ValueError,IndexError):return None
            out[sym]={'symbol':sym,'name':f[1],'price':num(3),'prev_close':num(4),'open':num(5),'volume_lots':num(6),'bid1':num(9),'ask1':num(19),'timestamp':f[30],'change_pct':num(32),'amount_cny':(num(37) or 0)*10000,'turnover_pct':num(38),'pe_ttm':num(39),'market_cap_100m':num(45),'pb':num(46),'limit_up':num(47),'limit_down':num(48)}
    return out

def collect(cfg,refresh=False):
    u=universe(cfg['max_symbols'],refresh); ok={};errors={}
    syms=u.symbol.tolist()+['sh000300']
    with ThreadPoolExecutor(cfg['workers']) as pool:
        tasks={pool.submit(history,s,cfg['history_bars'],refresh):s for s in syms}
        for i,fut in enumerate(as_completed(tasks)):
            s=tasks[fut]
            try:
                b=fut.result()
                if len(b)>=cfg['minimum_history']:ok[s]=b
                else:errors[s]='历史不足'
            except Exception as e:errors[s]=str(e)[:180]
            if (i+1)%100==0:print(f'历史进度 {i+1}/{len(syms)} 成功{len(ok)}',flush=True)
    meta={'retrieved_at':datetime.now(CN).isoformat(),'source':'Eastmoney hfq day + Tencent live quotes + Sina current universe','selected':len(u),'success':len(ok),'errors':errors,'universe_rule':'当前沪深主板非风险股按当前总市值降序取前N，存在幸存者和历史成分偏差','adjustment_warning':'后复权历史保留价格比例且避免长期高分红前复权接近零问题；仍非PIT数据库，须检查供应商算法修订','bar_volume_unit':'手（100股）；amount为当时未复权实际成交额元'}
    (ROOT/'data/source_audit.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2))
    return u,ok,meta
