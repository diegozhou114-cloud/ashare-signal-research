"""Offline original-cohort recovery plus fixed source-complete interim pool."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import uuid

import numpy as np
import pandas as pd
import requests

from asr_reference_ingest import ROOT, dump, sha
from asr_universe_v8 import DATA, load_intervals, read_status

SUBSET_SPEC=ROOT/'research/asr_v8_source_complete_subset.json'


def checked(path, expected):
    path=Path(path)
    if sha(path)!=expected:raise ValueError('Changed archived input '+str(path))
    return str(path.relative_to(ROOT)),expected


def merge_factors(b, factors, identity):
    b=b.copy()
    shares=b.volume_shares if 'volume_shares' in b else b.volume
    b['volume_shares']=shares
    b['volume']=shares/100  # Frozen causal66 models used lots, not shares.
    f=pd.DataFrame(factors).rename(columns={'d':'date','f':'adjust_factor'})
    f['date']=pd.to_datetime(f.date);f['adjust_factor']=pd.to_numeric(f.adjust_factor,errors='raise')
    f=f.sort_values('date')
    if f.date.duplicated().any() or not f.adjust_factor.gt(0).all():raise ValueError('Ambiguous Sina factors')
    b=b.drop(columns=['adjust_factor'],errors='ignore').sort_values('date')
    b=pd.merge_asof(b,f[['date','adjust_factor']],on='date',direction='backward')
    for col in ['open','high','low','close']:b[col]=b['raw_'+col]*b.adjust_factor
    b['candidate_interval']=b.date.ge(identity['candidate_from'])
    if identity['candidate_until_exclusive']:b['candidate_interval'] &= b.date.lt(identity['candidate_until_exclusive'])
    b['pit_eligible']=b.candidate_interval.map({True:None,False:False})
    valid=(b.raw_low.gt(0)&b.raw_high.ge(b.raw_low)&
        b.raw_open.between(b.raw_low-.0001,b.raw_high+.0001)&
        b.raw_close.between(b.raw_low-.0001,b.raw_high+.0001)&b.adjust_factor.gt(0)&
        b.volume_shares.ge(0)&b.amount.ge(0)&
        (~b.volume_shares.gt(0)|b.amount.between(b.raw_low*b.volume_shares*.99,b.raw_high*b.volume_shares*1.01)))
    b['source_row_valid']=valid & b.get('source_row_valid',True)
    return b


def one(row):
    symbol=row['symbol'];root=DATA/'subset_input_units_v2'/symbol;root.mkdir(parents=True,exist_ok=True)
    status=root/'status.json'
    if status.exists():
        saved=json.loads(status.read_text())
        if saved['spec_sha256']!=sha(SUBSET_SPEC) or saved['source_sha256']!=sha(Path(__file__)):
            raise ValueError('Changed interim import implementation/spec')
        if saved['ok']:
            if sha(DATA/saved['bars']['file'])!=saved['bars']['sha256']:raise ValueError('Changed interim bars')
            return saved
    attempt=root/uuid.uuid4().hex[:12];attempt.mkdir()
    result=dict(symbol=symbol,ok=False,spec_sha256=sha(SUBSET_SPEC),source_sha256=sha(Path(__file__)),inputs={})
    identity=load_intervals().set_index('symbol').loc[symbol].to_dict()
    try:
        if row['original599']:
            old=ROOT/'data_research/time_extension_v4';amount=ROOT/'data_research/asr_v5'
            m=json.loads((old/'manifest.json').read_text());a=json.loads((amount/'amount_manifest.json').read_text())
            q=json.loads((ROOT/'reports_v3/asr_v6/data_qualification.json').read_text())
            paths=[(old/'bars'/(symbol+'.csv'),m['files'][symbol+'.csv']),
                (old/'raw'/(symbol+'.json'),a['raw_receipt_sha256'][symbol+'.json']),
                (amount/'amount'/(symbol+'.csv'),a['files'][symbol+'.csv']),
                (ROOT/'data_research/asr_v6/qualified'/(symbol+'.csv.gz'),q['output_sha256'][symbol+'.csv.gz'])]
            result['inputs']=dict(checked(p,d) for p,d in paths)
            b=pd.read_csv(paths[0][0],parse_dates=['date'])
            amounts=pd.read_csv(paths[2][0],parse_dates=['date'])
            b=b.drop(columns=['amount']).merge(amounts[['date','amount_actual']],on='date',validate='one_to_one')
            b=b.rename(columns={'amount_actual':'amount'})
            status_table=pd.read_csv(paths[3][0],parse_dates=['date'],dtype={k:'boolean' for k in
                ['is_st','is_suspended','price_conflict','status_name_conflict']})
            b=b.merge(status_table[['date','is_st','is_suspended','price_conflict','status_name_conflict']],
                      on='date',how='left',validate='one_to_one')
            conflicts=b.price_conflict.fillna(False)|b.status_name_conflict.fillna(False)
            b.loc[conflicts,'is_st']=pd.NA
            b['source_row_valid']=~conflicts
            factors=json.loads(paths[1][0].read_text())['factors']
            result['price_source']='v4_raw+v5_actual_amount+v6_status+preserved_sina_factors'
        else:
            value=read_status(symbol)
            if not value or not value['ok']:raise ValueError('Frozen additional code lost source coverage')
            p=DATA/value['bars']['file'];result['inputs'][str(p.relative_to(ROOT))]=value['bars']['sha256']
            b=pd.read_parquet(p)
            r=requests.get('https://finance.sina.com.cn/realstock/company/'+symbol+'/hfq.js',
                headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'},timeout=(5,15))
            target=attempt/'sina_hfq.js';target.write_bytes(r.content)
            result['inputs'][str(target.relative_to(ROOT))]=sha(target)
            r.raise_for_status();text=r.text
            factors=json.JSONDecoder().raw_decode(text[text.index('{'):])[0]['data']
            if not factors:raise ValueError('Empty additional-code Sina factor catalog')
            result['price_source']=value['price_source']+'+common_sina_factors'
        b=merge_factors(b,factors,identity)
        target=attempt/'bars.parquet';b.to_parquet(target,index=False,compression='zstd')
        result.update(ok=True,rows=len(b),bars=dict(file=str(target.relative_to(DATA)),sha256=sha(target)))
    except Exception as exc:result['error']=str(exc)[:1000]
    dump(attempt/'status.json',result);dump(status,result)
    return result


def run():
    spec=json.loads(SUBSET_SPEC.read_text());path=ROOT/spec['membership_file']
    if sha(path)!=spec['membership_sha256']:raise ValueError('Changed frozen interim membership')
    codes=pd.read_csv(path)
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(one,codes.to_dict('records')))
    result=dict(scope=spec['scope'],spec_sha256=sha(SUBSET_SPEC),source_sha256=sha(Path(__file__)),
        requested=len(codes),successful=sum(v['ok'] for v in results),complete=True,results=results,
        failed=[dict(symbol=v['symbol'],error=v['error']) for v in results if not v['ok']],
        complete_original_codes=sum(v['ok'] and v['symbol'] in set(codes.loc[codes.original599,'symbol']) for v in results),
        selection_bias='Source availability; not an all-market random sample',strict_pit_qualified=False)
    dump(DATA/'subset_manifest.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='results'},ensure_ascii=False))
    return result


def verified_subset():
    value=json.loads((DATA/'subset_manifest.json').read_text());spec=json.loads(SUBSET_SPEC.read_text())
    if (not value['complete'] or value['spec_sha256']!=sha(SUBSET_SPEC) or
        value['source_sha256']!=sha(Path(__file__)) or value['requested']!=spec['candidates'] or
        value['complete_original_codes']!=599):raise ValueError('Incomplete/changed fixed interim subset')
    if {v['symbol'] for v in value['results']}!=set(pd.read_csv(ROOT/spec['membership_file']).symbol):
        raise ValueError('Interim membership changed')
    for record in value['results']:
        if record['ok']:
            if sha(DATA/record['bars']['file'])!=record['bars']['sha256']:raise ValueError('Changed interim bars')
            for name,digest in record['inputs'].items():checked(ROOT/name,digest)
    return value


if __name__=='__main__':run()
