"""Versioned full-main-board collection; never changes the old 600-stock snapshot."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone
import gzip
import hashlib
import fcntl
import io
import json
import socket
import time
import uuid
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from asr_reference_ingest import ROOT, dump, sha
from data_sources import is_main

SPEC = ROOT/'research/asr_v8_expanded_universe.json'
DATA = ROOT/'data_research/asr_v8'
FIELDS = 'date,code,open,high,low,close,preclose,volume,amount,tradestatus,isST'
CONNECTED = False


def checked_query(query):
    rows = []
    while query.error_code == '0' and query.next():
        rows.append(query.get_row_data())
    if query.error_code != '0':
        raise ValueError('Baostock: '+query.error_msg)
    return dict(fields=query.fields, rows=rows, error_code=query.error_code, error_msg=query.error_msg)


def eastmoney_raw(symbol, spec, directory, receipts):
    url = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
    params = dict(secid=('1.' if symbol.startswith('sh') else '0.')+symbol[2:], klt=101, fqt=0,
        beg=spec['data_start'].replace('-',''), end=spec['cutoff'].replace('-',''), lmt=10000,
        fields1='f1,f2,f3,f4,f5,f6', fields2='f51,f52,f53,f54,f55,f56,f57')
    r=requests.get(url,params=params,timeout=(5,spec['source_timeout_seconds']))
    path=directory/'eastmoney.http.gz';path.write_bytes(gzip.compress(r.content,mtime=0))
    receipts.append(dict(file=str(path.relative_to(DATA)),sha256=sha(path),url=r.url,status=r.status_code))
    r.raise_for_status();value=r.json();data=value.get('data') or {}
    if str(data.get('code')) != symbol[2:] or value.get('rc') != 0 or not data.get('klines'):
        raise ValueError('HTTP raw missing/wrong identity')
    rows=[]
    for line in data['klines']:
        d,o,c,h,l,v,a=line.split(',')[:7]
        rows.append([d,symbol[:2]+'.'+symbol[2:],o,h,l,c,'',str(float(v)*100),a,'',''])
    return dict(fields=FIELDS.split(','),rows=rows,error_code='0',error_msg='',source='eastmoney_raw')


def sina_raw(symbol, spec, directory, receipts):
    url='https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData'
    r=requests.get(url,params=dict(symbol=symbol,scale=240,ma='no',datalen=6000),
                   timeout=(5,spec['source_timeout_seconds']))
    path=directory/'sina.http.gz';path.write_bytes(gzip.compress(r.content,mtime=0))
    receipts.append(dict(file=str(path.relative_to(DATA)),sha256=sha(path),url=r.url,status=r.status_code))
    r.raise_for_status();value=r.json()
    if not isinstance(value,list):raise ValueError('Sina raw is not a list')
    rows=[]
    for row in value:
        if spec['data_start'] <= row['day'] <= spec['cutoff']:
            rows.append([row['day'],symbol[:2]+'.'+symbol[2:],row['open'],row['high'],row['low'],
                         row['close'],'',row['volume'],'','',''])
    if not rows:raise ValueError('No Sina bars in requested range')
    return dict(fields=FIELDS.split(','),rows=rows,error_code='0',error_msg='',source='sina_raw+baostock_amount')


def sina_encoded_raw(symbol, spec, directory, receipts):
    from akshare.stock.cons import zh_sina_a_stock_hist_url, hk_js_decode
    from py_mini_racer import MiniRacer
    url=zh_sina_a_stock_hist_url.format(symbol)
    r=requests.get(url,timeout=(5,spec['source_timeout_seconds']))
    path=directory/'sina_encoded.http.gz';path.write_bytes(gzip.compress(r.content,mtime=0))
    receipts.append(dict(file=str(path.relative_to(DATA)),sha256=sha(path),url=r.url,status=r.status_code))
    r.raise_for_status()
    # Execute AKShare's static decompressor, never the downloaded provider script.
    with MiniRacer() as decoder:
        decoder.eval(hk_js_decode)
        values=decoder.call('d',r.text.split('=')[1].split(';')[0].replace('"',''))
    rows=[]
    for row in values:
        day=str(pd.Timestamp(row['date']).date())
        if spec['data_start'] <= day <= spec['cutoff']:
            rows.append([day,symbol[:2]+'.'+symbol[2:],str(row['open']),str(row['high']),str(row['low']),
                         str(row['close']),'',str(row['volume']),str(row.get('amount','')),'',''])
    if not rows:raise ValueError('No encoded Sina history in requested range')
    return dict(fields=FIELDS.split(','),rows=rows,error_code='0',error_msg='',source='akshare_sina_encoded_raw',
                decoder_sha256=hashlib.sha256(hk_js_decode.encode()).hexdigest())


def cached_price(symbol):
    status=DATA/'price_cache'/(symbol+'.json')
    if not status.exists():return None
    value=json.loads(status.read_text());spec=load_spec()
    if not value.get('ok'):return None
    if value['start']!=spec['data_start'] or value['end']!=spec['cutoff']:
        raise ValueError('Price cache date mismatch')
    for item in value['receipts']+[value['raw']]:
        if sha(DATA/item['file']) != item['sha256']:raise ValueError('Changed price cache')
    raw=json.loads(gzip.decompress((DATA/value['raw']['file']).read_bytes()))
    if raw['symbol']!=symbol or raw['end']!=spec['cutoff']:raise ValueError('Wrong raw cache identity')
    return raw,value['receipts']+[value['raw']]


def collect_price(identity):
    symbol=identity['symbol'];spec=load_spec()
    current=read_status(symbol)
    if current and (current.get('ok') or current.get('skipped')):
        return dict(symbol=symbol,ok=True,complete_data_cached=True)
    if cached_price(symbol):return dict(symbol=symbol,ok=True,price_cached=True)
    if identity['candidate_until_exclusive'] and identity['candidate_until_exclusive']<=spec['evaluation_start']:
        return dict(symbol=symbol,ok=True,skipped=True)
    directory=DATA/'price_cache'/symbol/uuid.uuid4().hex[:12]
    directory.mkdir(parents=True,exist_ok=False);receipts=[]
    result=dict(symbol=symbol,start=spec['data_start'],end=spec['cutoff'],ok=False,
                source_sha256=sha(Path(__file__)),observed_at=datetime.now(timezone.utc).isoformat())
    try:
        raw=sina_encoded_raw(symbol,spec,directory,receipts)
        raw.update(symbol=symbol,start=spec['data_start'],end=spec['cutoff'],observed_at=result['observed_at'])
        result.update(ok=True,rows=len(raw['rows']),raw=receipt(directory/'raw.json.gz',raw))
    except Exception as exc:result['error']=str(exc)[:1000]
    result['receipts']=receipts
    dump(directory/'status.json',result)
    dump(DATA/'price_cache'/(symbol+'.json'),result)
    return result


def prefetch_prices(symbols=None):
    identities=load_intervals()
    if symbols:identities=identities[identities.symbol.isin(symbols)]
    results=[];started=time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending=[pool.submit(collect_price,v) for v in identities.to_dict('records')]
        for future in as_completed(pending):
            value=future.result();results.append(value)
            if len(results)%100==0 or not value['ok']:
                print('PRICE_PREFETCH',len(results),'/',len(identities),value['symbol'],value['ok'],flush=True)
    dump(DATA/'price_prefetch_manifest.json',dict(results=sorted(results,key=lambda v:v['symbol']),
        requested=len(identities),successful=sum(v['ok'] for v in results),seconds=time.monotonic()-started,
        spec_sha256=sha(SPEC),source_sha256=sha(Path(__file__)),risk_and_factor_complete=False))
    print('PRICE PREFETCH COMPLETE',len(results),round(time.monotonic()-started,1),flush=True)


def load_spec():
    return json.loads(SPEC.read_text())


def load_intervals():
    path = ROOT/load_spec()['identity_intervals']
    old = json.loads((ROOT/'reports_v3/asr_v7/historical_universe.json').read_text())
    if sha(path) != old['output_sha256']['identity_intervals.csv']:
        raise ValueError('Changed v7 identity intervals')
    frame = pd.read_csv(path, dtype=str).fillna('')
    if len(frame) != 3490 or not frame.symbol.is_unique or not frame.symbol.map(is_main).all():
        raise ValueError('Unexpected historical universe')
    return frame


def normalize(raw, factors, identity):
    """No present-day name filter, no missing-ST/factor defaults, no alias backfill."""
    symbol = identity['symbol']
    b = pd.DataFrame(raw['rows'], columns=raw['fields'])
    if b.empty:
        raise ValueError('Empty price query is not price coverage')
    b['date'] = pd.to_datetime(b.date, errors='raise')
    if b.date.duplicated().any() or not b.date.is_monotonic_increasing:
        raise ValueError('Duplicate/unordered dates')
    if not b.code.eq(symbol[:2]+'.'+symbol[2:]).all():
        raise ValueError('Wrong provider identity')
    numeric = ['open', 'high', 'low', 'close', 'preclose', 'volume', 'amount']
    for col in numeric:
        b[col] = pd.to_numeric(b[col].replace('', np.nan), errors='raise')
    for col in ['isST', 'tradestatus']:
        if not b[col].isin(['0', '1', '']).all():
            raise ValueError('Unknown provider status encoding')
    b['is_st'] = b.isST.map({'0':False, '1':True})
    b['is_suspended'] = b.tradestatus.map({'0':True, '1':False})
    f = pd.DataFrame(factors['rows'], columns=factors['fields'])
    if f.empty:
        raise ValueError('No dated adjustment basis')
    f['date'] = pd.to_datetime(f.dividOperateDate, errors='raise')
    f['adjust_factor'] = pd.to_numeric(f.backAdjustFactor, errors='raise')
    if f.date.duplicated().any() or not f.date.is_monotonic_increasing or not f.adjust_factor.gt(0).all():
        raise ValueError('Ambiguous/invalid factors')
    b = pd.merge_asof(b, f[['date', 'adjust_factor']], on='date', direction='backward')
    for col in ['open', 'high', 'low', 'close']:
        b['raw_'+col] = b[col]
        b[col] = b[col]*b.adjust_factor
    b['candidate_interval'] = b.date.ge(pd.Timestamp(identity['candidate_from']))
    if identity['candidate_until_exclusive']:
        b['candidate_interval'] &= b.date.lt(pd.Timestamp(identity['candidate_until_exclusive']))
    # Only boundary exclusion is known; being inside a reconstructed envelope is NOT PIT proof.
    b['pit_eligible'] = b.candidate_interval.map({True:None, False:False})
    b['source_row_valid'] = (b.raw_low.gt(0) & b.raw_high.ge(b.raw_low) &
        b.raw_open.between(b.raw_low-.0001, b.raw_high+.0001) &
        b.raw_close.between(b.raw_low-.0001, b.raw_high+.0001) &
        b.volume.ge(0) & b.amount.ge(0) & b.adjust_factor.gt(0))
    # Actual amount is CNY, volume is shares. Preserve suspicious rows, forbid scoring them.
    traded = b.volume.gt(0)
    amount_ok = b.amount.between(b.raw_low*b.volume*.99, b.raw_high*b.volume*1.01)
    b['source_row_valid'] &= ~traded | amount_ok
    keep = ['date', 'open', 'high', 'low', 'close', 'volume', 'amount',
            'raw_open', 'raw_high', 'raw_low', 'raw_close', 'adjust_factor',
            'is_st', 'is_suspended', 'candidate_interval', 'pit_eligible', 'source_row_valid']
    return b[keep]


def receipt(path, value):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    path.write_bytes(gzip.compress(payload, mtime=0))
    return dict(file=str(path.relative_to(DATA)), sha256=sha(path))


def read_status(symbol):
    path = DATA/'status'/(symbol+'.json')
    if not path.exists():
        return None
    value = json.loads(path.read_text())
    spec=load_spec()
    accepted_specs=[sha(SPEC)]+spec['accepted_prior_collection_spec_sha256']
    accepted_sources=[sha(Path(__file__))]+spec['accepted_prior_collector_sha256']
    if value['spec_sha256'] not in accepted_specs or value['source_sha256'] not in accepted_sources:
        raise ValueError('Changed collector/spec; use a separately registered snapshot')
    if value.get('ok'):
        for item in value['receipts']+[value['bars']]:
            if sha(DATA/item['file']) != item['sha256']:
                raise ValueError('Changed source/cache '+item['file'])
    return value


def collect_one(identity):
    """A separate process per connection; no concurrent calls on Baostock's global socket."""
    import baostock as bs
    import baostock.util.socketutil as bs_socket
    import baostock.common.context as bs_context
    global CONNECTED
    spec, symbol = load_spec(), identity['symbol']
    saved = read_status(symbol)
    if saved and saved.get('ok'):
        return saved
    base = dict(symbol=symbol, spec_sha256=sha(SPEC), source_sha256=sha(Path(__file__)),
                observed_at=datetime.now(timezone.utc).isoformat(), ok=False)
    if identity['candidate_until_exclusive'] and identity['candidate_until_exclusive'] <= spec['evaluation_start']:
        base.update(skipped=True, reason='identity_ended_before_evaluation')
        dump(DATA/'status'/(symbol+'.json'), base)
        return base
    attempts = [] if saved is None else saved.get('attempts', [])
    for _ in range(spec['retries']):
        token = uuid.uuid4().hex[:12]
        directory = DATA/'raw'/symbol/token
        directory.mkdir(parents=True, exist_ok=False)
        receipts = []
        started = time.monotonic()
        log = io.StringIO()
        try:
            socket.setdefaulttimeout(spec['source_timeout_seconds'])
            with redirect_stdout(log):
                # ResultData.next() otherwise silently accepts a truncated page after socket failure.
                if not getattr(bs_socket.send_msg,'_asr_checked',False):
                    original_send=bs_socket.send_msg
                    def checked_send(message):
                        value=original_send(message)
                        if value is None or not value.strip():raise OSError('Incomplete Baostock page')
                        return value
                    checked_send._asr_checked=True
                    bs_socket.send_msg=checked_send
                if not CONNECTED:
                    login = bs.login()
                    if login.error_code != '0':raise ValueError('Login: '+login.error_msg)
                    CONNECTED=True
                code=symbol[:2]+'.'+symbol[2:]
                try:
                    cached=cached_price(symbol)
                    if cached:
                        raw,previous_receipts=cached;receipts.extend(previous_receipts)
                    else:raw=sina_encoded_raw(symbol,spec,directory,receipts)
                except Exception as exc:
                    log.write('Encoded Sina fallback: '+str(exc)+'\n')
                    try:
                        raw=eastmoney_raw(symbol,spec,directory,receipts)
                    except Exception as second:
                        log.write('HTTP fallback: '+str(second)+'\n')
                        try:raw=sina_raw(symbol,spec,directory,receipts)
                        except Exception as third:
                            log.write('Sina basic fallback: '+str(third)+'\n')
                            raw=checked_query(bs.query_history_k_data_plus(code,FIELDS,start_date=spec['data_start'],
                                              end_date=spec['cutoff'],frequency='d',adjustflag='3'))
                            raw['source']='baostock_raw_fallback'
                if raw['source'] != 'baostock_raw_fallback':
                    needs_amount=raw['source'].startswith('sina_raw+')
                    status_fields='date,code,'+('amount,' if needs_amount else '')+'tradestatus,isST'
                    st=checked_query(bs.query_history_k_data_plus(code,status_fields,
                           start_date=spec['data_start'],end_date=spec['cutoff'],frequency='d',adjustflag='3'))
                    receipts.append(receipt(directory/'status.json.gz',dict(source='baostock_historical_status',
                        symbol=symbol,start=spec['data_start'],end=spec['cutoff'],**st)))
                    lookup={r[0]:r[2:] for r in st['rows'] if r[1]==code}
                    for row in raw['rows']:
                        status=lookup.get(row[0],['','',''] if needs_amount else ['',''])
                        row[-2:]=status[-2:]
                        if needs_amount:row[8]=status[0]
                factors=checked_query(bs.query_adjust_factor(code,start_date='1990-01-01',end_date=spec['cutoff']))
                values=[raw,factors]
                for kind,v in zip(['raw','factors'],values):
                    v.update(symbol=symbol,start=spec['data_start'] if kind=='raw' else '1990-01-01',
                             end=spec['cutoff'],observed_at=base['observed_at'])
                    receipts.append(receipt(directory/(kind+'.json.gz'),v))
            b = normalize(*values, identity)
            if b.date.min() < pd.Timestamp(spec['data_start']) or b.date.max() > pd.Timestamp(spec['cutoff']):
                raise ValueError('Bars outside requested interval')
            target = directory/'bars.parquet'
            b.to_parquet(target, index=False, compression='zstd')
            attempts.append(dict(ok=True, receipts=receipts, seconds=time.monotonic()-started))
            base.update(ok=True, rows=len(b), first=str(b.date.min().date()), last=str(b.date.max().date()),
                price_source=raw['source'],
                inside_interval_rows=int(b.candidate_interval.sum()), invalid_rows=int((~b.source_row_valid).sum()),
                st_rows=int(b.is_st.eq(True).sum()), unknown_st_rows=int(b.is_st.isna().sum()),
                receipts=receipts, bars=dict(file=str(target.relative_to(DATA)), sha256=sha(target)))
            break
        except Exception as exc:
            CONNECTED=False
            old_socket=getattr(bs_context,'default_socket',None)
            if old_socket is not None:old_socket.close()
            attempts.append(dict(ok=False, error=str(exc)[:1000], receipts=receipts, seconds=time.monotonic()-started))
            time.sleep(.5)
        finally:
            (directory/'client.log').write_text(log.getvalue())
    base['attempts'] = attempts
    dump(DATA/'status'/(symbol+'.json'), base)
    return base


@contextmanager
def source_lock(path=None):
    path=Path(path) if path is not None else DATA/'.baostock.lock'
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as exc:raise RuntimeError('Another Baostock collector is active; concurrent connections forbidden') from exc
        try:yield
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


def connection_failure(value):
    if value.get('ok') or value.get('skipped'):return False
    error=value.get('attempts',[{}])[-1].get('error','')
    return 'Incomplete Baostock page' in error or error.startswith('Login:')


def collect(symbols=None):
    if load_spec()['data_workers'] != 1:raise ValueError('Baostock requires a single serialized connection')
    with source_lock():return _collect(symbols)


def _collect(symbols=None):
    spec = load_spec()
    for name in ['status', 'raw']:
        (DATA/name).mkdir(parents=True, exist_ok=True)
    identities = load_intervals()
    if symbols:
        identities = identities[identities.symbol.isin(symbols)]
        if set(identities.symbol) != set(symbols):
            raise ValueError('Symbols outside registered universe')
    results = []
    started = time.monotonic()
    consecutive_failures=0;aborted=False
    for identity in identities.to_dict('records'):
        value=collect_one(identity)
        results.append(value)
        consecutive_failures=consecutive_failures+1 if connection_failure(value) else 0
        if len(results)%50 == 0 or not value.get('ok'):
            print('COLLECT', len(results), '/', len(identities), value['symbol'], value.get('ok'),
                  'elapsed', round(time.monotonic()-started, 1), flush=True)
        if consecutive_failures>=3:
            aborted=True
            break
    result = dict(spec_sha256=sha(SPEC), collector_sha256=sha(Path(__file__)),
        identity_sha256=sha(ROOT/spec['identity_intervals']), requested=len(identities),
        successful=sum(x['ok'] for x in results), skipped=sum(x.get('skipped',False) for x in results),
        failed=[x['symbol'] for x in results if not x['ok'] and not x.get('skipped')],
        bars=sum(x.get('rows',0) for x in results), seconds=time.monotonic()-started,
        complete=not aborted, results=sorted(results, key=lambda x:x['symbol']), strict_pit_qualified=False)
    target = DATA/('manifest.json' if symbols is None else 'probe_manifest.json')
    dump(target, result)
    print({k:v for k,v in result.items() if k!='results'}, flush=True)
    if aborted:raise RuntimeError('Source unavailable after three consecutive final failures; prices/statuses retained for resume')
    return result


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--symbols');p.add_argument('--prices-only',action='store_true')
    a=p.parse_args();(prefetch_prices if a.prices_only else collect)(a.symbols.split(',') if a.symbols else None)
