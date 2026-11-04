"""AKShare日线与参考数据。参考快照及公告不自动升级为完整历史PIT状态。"""
import html
import importlib
import math
import re
import unicodedata
import pandas as pd
import requests
from data_sources import is_main


def client():
    try:
        return importlib.import_module('akshare')
    except ImportError as exc:
        raise RuntimeError('请先安装 requirements-data.txt') from exc


def history(symbol, start, end):
    """股票用东财原价；基准用腾讯指数接口，统一成交量为股、成交额为元。"""
    if not is_main(symbol) and symbol != 'sh000300':
        raise ValueError('仅接受沪深主板股票或基准sh000300')
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    if start > end:
        raise ValueError('开始日期晚于截止日期')
    ak = client()
    if symbol == 'sh000300':
        frame = ak.stock_zh_a_hist_tx(symbol=symbol, start_date=start.strftime('%Y%m%d'),
                                    end_date=end.strftime('%Y%m%d'), adjust='', timeout=8)
        frame = frame.rename(columns={'date': 'day', 'amount': 'amount_actual'})
        source = 'akshare_tencent_raw'
        # 此固定AKShare版本的腾讯适配器已经把成交量统一为股。
    else:
        frame = ak.stock_zh_a_hist(symbol=symbol[2:], period='daily',
                                 start_date=start.strftime('%Y%m%d'),
                                 end_date=end.strftime('%Y%m%d'), adjust='', timeout=8)
        frame = frame.rename(columns={'日期': 'day', '开盘': 'open', '收盘': 'close',
                                      '最高': 'high', '最低': 'low', '成交量': 'volume',
                                      '成交额': 'amount_actual'})
        source = 'akshare_eastmoney_raw'
        if 'volume' in frame:
            frame['volume'] = pd.to_numeric(frame.volume, errors='raise') * 100
    from source_router_v3 import normalize
    needed = ['day', 'open', 'high', 'low', 'close', 'volume', 'amount_actual']
    if not all(c in frame for c in needed):
        raise ValueError('AKShare原始日线为空或缺少字段')
    frame = frame[needed].copy()
    frame['amount_actual'] = pd.to_numeric(frame.amount_actual, errors='raise')
    if (frame.amount_actual.isna() | ~frame.amount_actual.map(math.isfinite)
            | (frame.amount_actual < 0)).any():
        raise ValueError('成交额无效')
    frame = normalize(frame, source, end, require_latest=False)
    frame = frame[frame.day >= start].reset_index(drop=True)
    if frame.empty:
        raise ValueError('请求区间没有行情；不能推断为停牌或退市')
    frame['symbol'] = symbol
    return frame


REFERENCE_CALLS = {
    'sh_listed': ('stock_info_sh_name_code', {'symbol': '主板A股'}),
    'sz_listed': ('stock_info_sz_name_code', {'symbol': 'A股列表'}),
    'sh_delisted': ('stock_info_sh_delist', {'symbol': '沪市'}),
    'sz_delisted': ('stock_info_sz_delist', {}),
    'sz_name_changes': ('stock_info_sz_change_name', {'symbol': '简称变更'}),
    'calendar': ('tool_trade_date_hist_sina', {}),
    'sh_delisted_raw': (None, {}),
}


def reference(name):
    if name == 'sh_delisted_raw':
        return sh_delisted_raw()
    function, kwargs = REFERENCE_CALLS[name]
    frame = getattr(client(), function)(**kwargs)
    if frame.empty:
        raise ValueError(f'{name}返回空表，不能认定历史记录为空')
    return frame


def sh_delisted_raw():
    """补存AKShare所用上交所原始字段；公司代码不能代替A股证券代码。"""
    url = 'https://query.sse.com.cn/commonQuery.do'
    params = {'sqlId': 'COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L', 'isPagination': 'true',
              'STOCK_TYPE': '1', 'COMPANY_STATUS': '3', 'type': 'inParams',
              'pageHelp.cacheSize': '1', 'pageHelp.beginPage': '1',
              'pageHelp.pageSize': '500', 'pageHelp.pageNo': '1', 'pageHelp.endPage': '1'}
    response = requests.get(url, params=params, headers={'User-Agent': 'Mozilla/5.0',
                            'Referer': 'https://www.sse.com.cn/assortment/stock/list/delisting/'},
                            timeout=(5, 20))
    response.raise_for_status()
    payload = response.json()
    frame = pd.DataFrame(payload['result'])
    total = int(payload['pageHelp']['total'])
    if frame.empty or len(frame) != total:
        raise ValueError('上交所退市原始表为空或分页未完整返回')
    needed = {'A_STOCK_CODE', 'COMPANY_CODE', 'STOCK_TYPE', 'LIST_BOARD', 'LIST_DATE', 'DELIST_DATE'}
    if not needed.issubset(frame.columns):
        raise ValueError('上交所退市原始字段缺失')
    frame.attrs['source_query'] = {'url': url, 'params': params, 'returned_total': total,
                                   'source': 'sse_official_via_akshare_upstream'}
    return frame


def name_state(name):
    """仅识别简称证据，不宣称所有历史变更已覆盖或可交易。"""
    if pd.isna(name) or not str(name).strip():
        return 'unknown'
    value = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(name))).upper()
    if '退' in value:
        return 'exit_name'
    return 'risk_warning_name' if re.match(r'^(?:S|G)?\*?ST', value) else 'normal_name'


def name_events(frame):
    needed = ['证券代码', '变更日期', '变更前简称', '变更后简称']
    if not all(c in frame for c in needed):
        raise ValueError('简称变更记录缺字段')
    out = frame[needed].rename(columns={'证券代码': 'code', '变更日期': 'effective_date',
                                        '变更前简称': 'before_name', '变更后简称': 'after_name'}).copy()
    out.code = out.code.astype(str).str.zfill(6)
    out['symbol'] = 'sz' + out.code
    out = out[out.symbol.map(is_main)].copy()
    out.effective_date = pd.to_datetime(out.effective_date, errors='raise')
    out['after_name_state'] = out.after_name.map(name_state)
    out['source'] = 'akshare_szse_name_changes'
    out['publication_time_verified'] = False
    out['history_complete'] = False
    return out.sort_values(['symbol', 'effective_date']).reset_index(drop=True)


def suspensions_on(frame, date):
    """按实际区间筛掉未来开始的停牌；保留来源不完整标志，不预测复牌。"""
    date = pd.Timestamp(date).normalize()
    starts = pd.to_datetime(frame['停牌时间'], errors='raise')
    ends = pd.to_datetime(frame['停牌截止时间'], errors='coerce')
    # 无结束日期不能证明在历史查询日仍停牌，另保留为未知候选。
    out = frame[(starts <= date) & (ends.isna() | (ends >= date))].copy()
    out = out.rename(columns={'名称': 'current_provider_name'})
    out = out.drop(columns=['预计复牌时间'], errors='ignore')
    out['asof'] = date
    out['suspension_state'] = ['unknown_end' if pd.isna(x) else 'observed_interval'
                               for x in ends.loc[out.index]]
    out['history_complete'] = False
    out['publication_time_verified'] = False
    return out.reset_index(drop=True)


def suspension_query(date):
    return client().stock_tfp_em(date=pd.Timestamp(date).strftime('%Y%m%d'))


def announcements(symbol, start, end):
    if not is_main(symbol):
        raise ValueError('公告查询只接受沪深主板股票')
    start, end = pd.Timestamp(start).normalize(), pd.Timestamp(end).normalize()
    frame = client().stock_zh_a_disclosure_report_cninfo(
        symbol=symbol[2:], market='沪深京', keyword='风险警示',
        start_date=start.strftime('%Y%m%d'), end_date=end.strftime('%Y%m%d'))
    if frame.empty:
        return pd.DataFrame(columns=['symbol', 'published_date', 'title', 'url', 'provider_name',
                                     'effective_date', 'event_verified'])
    frame = frame.rename(columns={'公告时间': 'published_date', '公告标题': 'title',
                                  '公告链接': 'url', '简称': 'provider_name'})
    frame.published_date = pd.to_datetime(frame.published_date, errors='raise')
    frame = frame[frame.published_date.between(start, end)].copy()
    frame.title = frame.title.map(lambda x: html.unescape(re.sub(r'<[^>]+>', '', str(x))))
    frame['symbol'] = symbol
    frame['effective_date'] = pd.NaT
    frame['event_verified'] = False
    # 包含申请、提示、叠加及部分撤销，必须读原文后才能形成历史状态。
    return frame
