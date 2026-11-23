"""Independent source-factor multiplication and frozen-score reconstruction."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

import joblib
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_forward_v53 import feature_row,name_reason


def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(file):
    return json.loads((ROOT/file).read_text())


def independent_factors(file,symbol):
    text=(ROOT/file).read_text()
    match=re.match(r'\s*var\s+'+re.escape(symbol)+r'hfq\s*=\s*',text)
    assert match is not None,symbol
    data,end=json.JSONDecoder().raw_decode(text,match.end())
    assert re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*',text[end:])
    rows=[(r['d'],float(r['f'])) if isinstance(r,dict) else (r[0],float(r[1])) for r in data['data']]
    result=pd.DataFrame(rows,columns=['date','factor']).sort_values('date').reset_index(drop=True)
    assert not result.date.duplicated().any() and np.isfinite(result.factor).all() and result.factor.gt(0).all()
    return result


def verify(spec_file):
    spec,result=load(spec_file),None
    public,directory=ROOT/spec['report_directory'],ROOT/spec['data_directory']
    result=load(str((public/'summary.json').relative_to(ROOT)))
    assert result['spec_sha256']==sha(ROOT/spec_file)
    assert subprocess.check_output(['git','show',result['registration_commit']+':'+spec_file],cwd=ROOT)==(ROOT/spec_file).read_bytes()
    for file,digest in spec['frozen_sha256'].items():
        assert sha(ROOT/file)==digest,file
    raw,factors=load(spec['raw_summary']),load(spec['factor_summary'])
    assert raw['source_complete'] and factors['source_complete']
    assert result['raw_summary_sha256']==sha(ROOT/spec['raw_summary'])
    assert result['factor_summary_sha256']==sha(ROOT/spec['factor_summary'])
    raw_audit=load(spec['raw_audit'])
    assert raw_audit['status']=='PASS_FIXED_UNIVERSE_SOURCE_AND_SCORING'
    assert raw_audit['summary_sha256']==sha(ROOT/spec['raw_summary'])
    factor_profile=load(spec['factor_protocol'])
    assert factors['spec_sha256']==sha(ROOT/spec['factor_protocol'])
    for file,digest in factors['raw_receipts_sha256'].items():
        assert sha(ROOT/factor_profile['data_directory']/file)==digest,file
    assert factors['new_http_requests']==len(list((ROOT/factor_profile['data_directory']).rglob('http/*/request.json')))<=3048
    ids=sorted(r['symbol'] for r in load(spec['universe']) if r['reason'] is None)
    raw_map,factor_map={r['symbol']:r for r in raw['records']},{r['symbol']:r for r in factors['records']}
    assert len(ids)==3052 and sorted(raw_map)==sorted(factor_map)==ids
    assert [r['symbol'] for r in result['records']]==ids
    parts,total_rows,training_checks=[],0,[]
    for record in result['records']:
        symbol=record['symbol'];prices,events=raw_map[symbol],factor_map[symbol]
        assert events['ok'] and sha(ROOT/events['source_response'])==events['source_response_sha256']
        source_factors=independent_factors(events['source_response'],symbol)
        assert sha(events['factors'])==events['factors_sha256']
        pd.testing.assert_frame_equal(pd.read_parquet(events['factors']),source_factors,check_exact=True)
        if not events['cached']:
            http=Path(events['factors']).parent/'http/01'
            request,receipt=json.loads((http/'request.json').read_text()),json.loads((http/'receipt.json').read_text())
            assert request['url']=='https://finance.sina.com.cn/realstock/company/'+symbol+'/hfq.js'
            assert receipt['http_status']==200 and receipt['ok'] and receipt['retries']==receipt['redirects_followed']==0
            assert sha(http/'response.bin')==events['source_response_sha256']
            assert len(list(http.parent.glob('*/request.json')))==1
        assert sha(ROOT/prices['bars'])==prices['bars_sha256']
        original=pd.read_parquet(ROOT/prices['bars'])
        aligned=pd.merge_asof(pd.DataFrame({'date':pd.to_datetime(original.date)}),
                              source_factors.assign(date=pd.to_datetime(source_factors.date)),on='date',direction='backward')
        assert aligned.factor.notna().all()
        expected=original.copy();expected['adjust_factor']=aligned.factor.to_numpy()
        for col in ('open','close','high','low'):
            expected[col]=np.multiply(original['raw_'+col].to_numpy(),aligned.factor.to_numpy())
        assert sha(ROOT/record['bars'])==record['bars_sha256']
        pd.testing.assert_frame_equal(pd.read_parquet(ROOT/record['bars']),expected,check_exact=True)
        assert record['raw_source_sha256']==prices['bars_sha256'] and record['factor_source_sha256']==events['factors_sha256']
        assert record['rows']==len(expected) and record['first']==expected.date.iloc[0] and record['last']==expected.date.iloc[-1]
        total_rows+=len(expected)
        values,reason=feature_row(expected,spec['end']);reason=name_reason(prices['provider_name']) or reason
        assert reason==record['feature_exclusion_reason']
        if reason is None:
            values['date'],values['symbol']=spec['end'],symbol
            values['turnover20']=float(original.amount.tail(20).mean());parts.append(values)
        if symbol in spec['training_compatibility_symbols']:
            train=pd.read_csv(ROOT/'data_research/time_extension_v4/bars'/(symbol+'.csv'))
            train=train[train.date.ge('2025-01-01')].reset_index(drop=True)
            merged=pd.merge_asof(train.assign(date=pd.to_datetime(train.date)),
                                  source_factors.assign(date=pd.to_datetime(source_factors.date)),on='date',direction='backward')
            np.testing.assert_array_equal(merged.factor,merged.adjust_factor)
            error=float((merged.raw_close*merged.factor-merged.close).abs().max())
            assert error<3e-13
            training_checks.append(dict(symbol=symbol,rows=len(train),factor_error=0.,max_price_error=error))
    panel=pd.concat(parts,ignore_index=True).sort_values('symbol').reset_index(drop=True)
    assert sha(directory/'features.parquet')==result['features_sha256']
    pd.testing.assert_frame_equal(pd.read_parquet(directory/'features.parquet'),panel,check_exact=True)
    assert result['source_symbols']==3052 and result['source_rows']==total_rows and result['current_feature_rows']==len(panel)
    models={name:joblib.load(ROOT/file) for name,file in spec['models'].items()}
    assert set(models)==set(result['rankings'])=={'asr','ridge','asr_ranker_v58'}
    parity,source_rank_changes={},{}
    for name,bundle in models.items():
        assert bundle['features']==models['asr']['features'] and len(bundle['features'])==66
        assert all(panel[c].dtype==np.dtype('float32') for c in bundle['features'])
        predictions=np.asarray(bundle['model'].predict(panel[bundle['features']]),dtype=float)
        assert np.isfinite(predictions).all()
        expected=panel[['date','symbol','turnover20']].assign(score=predictions).sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        item=result['rankings'][name]
        assert sha(ROOT/item['file'])==item['sha256']
        actual=pd.read_csv(ROOT/item['file'])
        pd.testing.assert_frame_equal(actual,expected,check_exact=False,rtol=1e-14,atol=1e-14)
        parity[name]=len(actual)
        previous=pd.read_csv(ROOT/raw['diagnostic_scores'][name]['file'])
        assert set(previous.symbol)==set(actual.symbol)
        source_rank_changes[name]=dict(top20_overlap_with_vendor_hfq=len(set(previous.symbol.head(20))&set(actual.symbol.head(20))),
                                       changed_rank_positions=int((previous.symbol!=actual.symbol).sum()))
    assert result['new_training_runs']==result['new_account_replays']==result['new_full_pool_signal_days']==0
    assert result['qualified_win_rate'] is result['whole_history_net_metrics'] is None
    output=dict(status='PASS_TRAINING_CONVENTION_SOURCE_AND_THREE_MODEL_PARITY',
                verified_at=datetime.now(timezone.utc).isoformat(),verifier_sha256=sha(Path(__file__)),
                summary_sha256=sha(public/'summary.json'),source_symbols=3052,normalized_rows=total_rows,
                feature_rows=len(panel),model_parity_rows=parity,training_source_compatibility=training_checks,
                source_rank_changes=source_rank_changes,qualified_win_rate=None)
    with (public/'source_and_model_audit.json').open('x') as handle:
        json.dump(output,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':
    verify(sys.argv[1])
