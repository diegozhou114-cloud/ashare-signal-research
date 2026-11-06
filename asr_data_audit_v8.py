"""Non-mutating source/coverage comparisons, independent of model outcomes."""
from contextlib import redirect_stdout
import io
import json
import socket
import uuid

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_universe_v8 import DATA, checked_query, load_spec, receipt, source_lock


def run():
    with source_lock():return _run()


def _run():
    spec=load_spec();manifest=json.loads((DATA/'manifest.json').read_text())
    assert manifest['complete'] and manifest['requested']==3490
    old=ROOT/'data_research/time_extension_v4'
    original=json.loads((old/'manifest.json').read_text())
    rows=[];differences=[]
    for record in manifest['results']:
        if not record['ok']:continue
        path=DATA/record['bars']['file'];assert sha(path)==record['bars']['sha256']
        b=pd.read_parquet(path)
        item=dict(symbol=record['symbol'],source=record['price_source'],rows=len(b),
            valid_rows=int(b.source_row_valid.sum()),missing_st=int(b.is_st.isna().sum()),
            st_rows=int(b.is_st.eq(True).sum()),missing_factors=int(b.adjust_factor.isna().sum()),
            latest=str(b.date.max().date()),overlap=0,price_conflicts=0,volume_conflicts=0)
        prior=old/'bars'/(record['symbol']+'.csv')
        if prior.exists():
            assert sha(prior)==original['files'][prior.name]
            a=pd.read_csv(prior,parse_dates=['date'])
            a['volume']=a.volume_shares
            compare=['raw_open','raw_high','raw_low','raw_close','volume']
            x=a[['date']+compare].merge(b[['date']+compare],on='date',suffixes=('_old','_new'),validate='one_to_one')
            bad=np.zeros(len(x),dtype=bool)
            for col in compare[:4]:
                bad|=(x[col+'_old']-x[col+'_new']).abs().gt(.011).to_numpy()
            volume=(x.volume_old-x.volume_new).abs().gt(x.volume_old.abs().clip(lower=100)*.002+100)
            item.update(overlap=len(x),price_conflicts=int(bad.sum()),volume_conflicts=int(volume.sum()))
            for z in x[bad|volume].to_dict('records'):
                differences.append(dict(symbol=record['symbol'],**z))
        rows.append(item)
    pub=ROOT/'reports_v3/asr_v8';pub.mkdir(parents=True,exist_ok=True)
    table=pd.DataFrame(rows);table.to_csv(pub/'data_quality_by_symbol.csv',index=False)
    pd.DataFrame(differences,columns=['symbol','date']+[c+s for c in
        ['raw_open','raw_high','raw_low','raw_close','volume'] for s in ['_old','_new']]).to_csv(pub/'source_disagreements.csv',index=False)
    # Fixed controls chosen for an ordinary stock, alias and delisting, not for return outcomes.
    import baostock as bs
    import baostock.common.context as context
    socket.setdefaulttimeout(20);log=io.StringIO();controls=[]
    directory=DATA/'hfq_controls'/uuid.uuid4().hex[:12];directory.mkdir(parents=True,exist_ok=False)
    try:
        with redirect_stdout(log):
            login=bs.login()
            if login.error_code!='0':raise ValueError('HFQ control login failed')
            for symbol,start,end in [('sh600036','2013-01-04','2013-01-11'),
                    ('sz001872','2019-01-02','2019-01-11'),('sh600270','2018-07-06','2018-07-13')]:
                matches=[v for v in manifest['results'] if v['symbol']==symbol and v['ok']]
                if not matches:
                    controls.append(dict(symbol=symbol,passed=False,error='No collected control bars'));continue
                q=checked_query(bs.query_history_k_data_plus(symbol[:2]+'.'+symbol[2:],'date,open,close',
                        start_date=start,end_date=end,frequency='d',adjustflag='1'))
                rec=receipt(directory/(symbol+'.json.gz'),dict(source='baostock_hfq_control',symbol=symbol,start=start,end=end,**q))
                x=pd.DataFrame(q['rows'],columns=q['fields']);x['date']=pd.to_datetime(x.date)
                for col in ['open','close']:x[col]=pd.to_numeric(x[col],errors='raise')
                b=pd.read_parquet(DATA/matches[0]['bars']['file'])
                x=x.merge(b[['date','open','close']],on='date',suffixes=('_provider','_derived'))
                error=max((x.open_provider-x.open_derived).abs().max(),(x.close_provider-x.close_derived).abs().max())
                controls.append(dict(symbol=symbol,rows=len(x),passed=bool(len(x)>0 and error<.0001),
                                     maximum_price_error=float(error),receipt=rec))
    finally:
        connection=getattr(context,'default_socket',None)
        if connection is not None:connection.close()  # no anonymous-user logout during other collectors
        (directory/'client.log').write_text(log.getvalue())
    result=dict(status='SOURCE_AUDIT_DIAGNOSTIC_NOT_PIT_CERTIFICATION',
        symbols=len(table),rows=int(table.rows.sum()),valid_rows=int(table.valid_rows.sum()),
        missing_st=int(table.missing_st.sum()),missing_factors=int(table.missing_factors.sum()),
        st_rows=int(table.st_rows.sum()),legacy_raw_overlap_rows=int(table.overlap.sum()),
        legacy_price_conflict_rows=int(table.price_conflicts.sum()),legacy_volume_conflict_rows=int(table.volume_conflicts.sum()),
        price_sources=table.source.value_counts().to_dict(),hfq_controls=controls,
        control_passed=all(v['passed'] for v in controls),spec_sha256=sha(ROOT/'research/asr_v8_expanded_universe.json'),
        manifest_sha256=sha(DATA/'manifest.json'),source_sha256=sha(ROOT/'asr_data_audit_v8.py'),
        note='Cross-source differences are retained, not resolved by model performance. No historical rows are silently overwritten')
    dump(pub/'data_quality.json',result);print(json.dumps(result,ensure_ascii=False));return result


if __name__=='__main__':run()
