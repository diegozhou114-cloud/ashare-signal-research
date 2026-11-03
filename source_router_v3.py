"""原始日线路由；AKShare为额外客户端，不算独立于其底层平台的数据源。"""
from datetime import datetime
import json,math
import pandas as pd
import requests
from data_sources import CN
SINA='https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData'
TENCENT='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
EASTMONEY='https://push2his.eastmoney.com/api/qt/stock/kline/get'
class SourceUnavailable(RuntimeError):
    def __init__(self,attempts):
        self.attempts=attempts
        super().__init__(json.dumps(attempts,ensure_ascii=False))
def request(url,params=None):
    r=requests.get(url,params=params,headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'},timeout=(3,8))
    r.raise_for_status();return r

def normalize(rows,source,expected,require_latest=True):
    """拒绝非法OHLC/重复日；仅保留expected及以前，不补造尚未发布数据。"""
    b=pd.DataFrame(rows)
    cols=['day','open','high','low','close','volume']
    if b.empty or any(c not in b for c in cols):raise ValueError('缺少日线字段')
    b.day=pd.to_datetime(b.day,errors='raise').dt.normalize()
    for c in cols[1:]:b[c]=pd.to_numeric(b[c],errors='raise')
    if b.day.duplicated().any():raise ValueError('重复日线日期')
    if not b[cols[1:]].map(math.isfinite).all().all():raise ValueError('日线包含非有限数值')
    if (b[['open','high','low','close']]<=0).any().any() or (b.volume<0).any():raise ValueError('原始价格/成交量非法')
    if ((b.high+1e-6<b[['open','close','low']].max(axis=1))|(b.low-1e-6>b[['open','close','high']].min(axis=1))).any():raise ValueError('OHLC关系错误')
    b=b[b.day<=pd.Timestamp(expected)].sort_values('day')
    if b.empty or (require_latest and b.day.max()!=pd.Timestamp(expected)):raise ValueError(f'日线未到期望日{pd.Timestamp(expected).date()}；实际{b.day.max()}')
    b['source']=source
    return b.reset_index(drop=True)

def sina(symbol,count,expected):
    j=request(SINA,{'symbol':symbol,'scale':240,'ma':'no','datalen':count}).json()
    if not isinstance(j,list):raise ValueError('新浪日线不是数组')
    return normalize(j,'sina_raw',expected)

def tencent(symbol,count,expected):
    j=request(TENCENT,{'param':f'{symbol},day,,,{count},'}).json()
    d=j.get('data',{}).get(symbol,{})
    # 只读day，绝不把qfqday当未复权原价。
    a=d.get('day',[])
    rows=[dict(zip(['day','open','close','high','low','volume'],x[:6]))for x in a]
    for x in rows:x['volume']=float(x['volume'])*100
    return normalize(rows,'tencent_raw',expected)

def eastmoney(symbol,count,expected):
    # 股票与沪深300使用原价；成交额单位元，不参与模型特征定义切换。
    secid=('1.'if symbol.startswith('sh')else'0.')+symbol[2:]
    beg=(pd.Timestamp(expected)-pd.Timedelta(days=max(60,count*2))).strftime('%Y%m%d')
    j=request(EASTMONEY,{'secid':secid,'klt':101,'fqt':0,'beg':beg,'end':pd.Timestamp(expected).strftime('%Y%m%d'),'lmt':count+5,'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56,f57'}).json()
    a=(j.get('data')or{}).get('klines',[]);rows=[]
    for x in a:
        f=x.split(',');rows.append({'day':f[0],'open':f[1],'close':f[2],'high':f[3],'low':f[4],'volume':float(f[5])*100,'amount_actual':float(f[6])})
    return normalize(rows,'eastmoney_raw',expected)

def akshare(symbol,count,expected):
    from akshare_source import history
    start=pd.Timestamp(expected)-pd.Timedelta(days=max(60,count*2))
    b=history(symbol,start,expected)
    # 历史采集允许退市/停牌后无新行情；日更新仍严格要求达到期望日。
    return normalize(b.tail(count),b.source.iloc[0],expected)

PROVIDERS={'sina':sina,'tencent':tencent,'eastmoney':eastmoney,'akshare':akshare}
def fetch_raw(symbol,expected,count=35,order=('sina','tencent','eastmoney','akshare')):
    attempts=[]
    for name in order:
        try:
            b=PROVIDERS[name](symbol,count,expected)
            attempts.append({'provider':name,'source':str(b.source.iloc[0]),'ok':True,'last':str(b.day.max().date()),'rows':len(b)})
            return b,attempts
        except Exception as e:attempts.append({'provider':name,'ok':False,'error':str(e)[:180]})
    raise SourceUnavailable(attempts)

def fetch_factors(symbol):
    if symbol=='sh000300':return [{'d':'1900-01-01','f':'1'}]
    text=request(f'https://finance.sina.com.cn/realstock/company/{symbol}/hfq.js').text
    j=json.JSONDecoder().raw_decode(text[text.index('{'):])[0];f=j.get('data',[])
    if not f:raise ValueError('历史HFQ因子为空')
    # 不用未来因子回填；完整因子数据由assemble再次检查。
    for x in f:
        z=float(x['f'])
        if not math.isfinite(z)or z<=0:raise ValueError('非法复权因子')
        pd.Timestamp(x['d'])
    return f

def cross_check(old,new,tolerance=.011):
    """对重叠历史原价复核，不拿HFQ比较原价。腾讯量按手取整允许少量差异。"""
    a=old[['date','raw_open','raw_high','raw_low','raw_close','volume_shares']].merge(new,left_on='date',right_on='day')
    if a.empty:raise ValueError('备用来源与缓存无重叠，需全量审计')
    for k in ['open','high','low','close']:
        if ((a['raw_'+k]-a[k]).abs()>tolerance).any():raise ValueError('重叠原始OHLC不一致，禁止拼接')
    if ((a.volume_shares-a.volume).abs()>a.volume_shares.abs().clip(lower=100)*.002+100).any():raise ValueError('成交量单位/差异异常，禁止拼接')
    return len(a)
