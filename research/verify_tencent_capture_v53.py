"""Reconcile raw payloads, features and both frozen-model rankings without labels."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess

import joblib
import numpy as np
import pandas as pd

from asr_forward_v53 import feature_row, sha

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v53'
DAY = '2026-11-13'


def saved(name):
    return json.loads((ROOT/name).read_text())


def run():
    base = f'reports_v3/asr_v53/tencent_forward/{DAY}'
    capture = saved(base+'/capture.json')
    spec = saved('research/asr_v53_tencent_capture.json')
    commit = capture['registration_commit']
    committed = subprocess.check_output(['git','show','-s','--format=%cI',commit],cwd=ROOT).decode().strip()
    assert datetime.fromisoformat(committed) < datetime.fromisoformat(capture['started_at'])
    for name in ['research/asr_v53_tencent_capture.json']+list(spec['frozen_sha256']):
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT), name
    for name,digest in spec['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    for name,digest in capture['evidence_sha256'].items():assert sha(ROOT/name)==digest,name
    universe=saved(base+'/universe.json');rows=saved(base+'/outcomes.json')
    requested={r['symbol'] for r in universe if r['reason'] is None}
    assert len(rows)==len(requested)==len({r['symbol'] for r in rows})
    assert requested=={r['symbol'] for r in rows}
    assert sorted([json.loads(s) for s in (ROOT/f'data_research/asr_v53/tencent_forward/{DAY}/outcomes.jsonl').read_text().splitlines()],key=lambda r:r['symbol'])==rows
    assert capture['source_success']==sum(r['ok'] for r in rows)
    assert capture['source_failed']==sum(not r['ok'] for r in rows)
    assert capture['feature_eligible']==sum(r['eligible'] for r in rows)
    assert capture['status']=='PAPER_ONLY_BLOCKED'
    assert capture['qualified_win_rate'] is None and capture['whole_history_net_metrics'] is None
    assert not any(capture[k] for k in ['future_returns_observed','model_retrained','parameter_search','new_market_replay','strict_pit_qualified','historical_accounts_modified'])
    diagnostic_path=ROOT/f'reports_v3/asr_v53/diagnostic_forward/{DAY}/capture.json'
    diagnostic=json.loads(diagnostic_path.read_text()) if diagnostic_path.exists() else None
    scoring=capture if capture['capture_complete'] else diagnostic
    matrix=pd.read_parquet(ROOT/scoring['common_input']['file']) if scoring is not None else None
    http=[];checked=0
    for path in (ROOT/f'data_research/asr_v53/tencent_forward/{DAY}/http').rglob('receipts.json'):
        items=json.loads(path.read_text());assert len(items)==1
        for item in items:
            http.append(item)
            if 'file' in item:assert sha(ROOT/item['file'])==item['sha256']
            else:assert item['error']
    for row in rows:
        if not row['ok']:continue
        symbol=row['symbol'];b=pd.read_parquet(ROOT/row['bars_file'])
        assert b.date.is_unique and b.date.is_monotonic_increasing and b.date.max()<=DAY
        source=ROOT/f"data_research/asr_v53/tencent_forward/{DAY}/http/{symbol}/attempt{row['attempt']}"
        parsed={}
        for mode,key in [('raw','day'),('hfq','hfqday')]:
            receipt=json.loads((source/mode/'receipts.json').read_text())[0]
            text=(ROOT/receipt['file']).read_text()
            values=json.loads(text[text.index('{'):])['data'][symbol][key]
            assert not any(v[0]>DAY for v in values)
            values=[v for v in values if v[0]>='2025-01-01'];parsed[mode]=values
            assert [v[0] for v in values]==b.date.tolist()
            for index,col in enumerate(['open','close','high','low'],1):
                np.testing.assert_array_equal(b[('raw_' if mode=='raw' else '')+col],[float(v[index]) for v in values])
            np.testing.assert_array_equal(b.volume,[float(v[5]) for v in values])
        np.testing.assert_array_equal(b.amount,[float(v[8])*10000 for v in parsed['raw']])
        expected=len(b)>=251 and b.date.iloc[-1]==DAY and b.volume.iloc[-1]>0 and b.amount.tail(20).mean()>=30000000
        assert row['eligible']==expected
        if expected and matrix is not None:
            # Same frozen causal feature function, separately recomputed from every raw-reconciled series.
            features,reason=feature_row(b,DAY);assert reason is None
            actual=matrix[matrix.symbol.eq(symbol)]
            assert len(actual)==1 and actual.date.iloc[0]==DAY
            np.testing.assert_array_equal(actual[features.columns].to_numpy(),features.to_numpy())
            assert actual.turnover20.iloc[0]==b.amount.tail(20).mean()
        checked+=1
        if checked%500==0:print('RECONCILED',checked,flush=True)
    if matrix is not None:
        if capture['capture_complete']:assert capture['source_failed']==0
        else:
            assert diagnostic['scope']=='SOURCE_AVAILABLE_SUBSET_DIAGNOSTIC'
            assert diagnostic['full_pool_capture_complete'] is False
            assert not diagnostic['counts_as_primary_complete_cohort']
            assert diagnostic['qualified_win_rate'] is None and diagnostic['whole_history_net_metrics'] is None
            assert diagnostic['source_failed']==capture['source_failed']
            assert diagnostic['source_capture_sha256']==sha(ROOT/base/'capture.json')
            assert not list((ROOT/base).glob('*ranking*'))
        common=scoring['common_input']
        assert sha(ROOT/common['file'])==common['sha256']
        assert set(matrix.symbol)=={r['symbol'] for r in rows if r['eligible']}
        assert matrix.symbol.is_unique and matrix.symbol.is_monotonic_increasing
        assert hashlib.sha256(('\n'.join(matrix.symbol)+'\n').encode()).hexdigest()==common['symbol_sha256']
        overlap=[];features=None
        for name,model in spec['models'].items():
            bundle=joblib.load(ROOT/model['file'])
            if features is None:features=bundle['features']
            assert features==bundle['features']
            assert all(matrix[col].dtype==np.dtype('float32') for col in features)
            predicted=np.asarray(bundle['model'].predict(matrix[features]),dtype=float)
            expected=matrix[['date','symbol','turnover20']].assign(score=predicted).sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
            record=scoring['rankings'][name]
            assert record['common_input_sha256']==common['sha256']
            actual=pd.read_csv(ROOT/record['file'])
            assert actual.symbol.tolist()==expected.symbol.tolist()
            np.testing.assert_allclose(actual.score,expected.score,rtol=1e-12,atol=1e-14)
            ranking_directory=(ROOT/record['file']).parent
            assert pd.read_csv(ranking_directory/(name+'_top20.csv')).symbol.tolist()==expected.symbol.head(20).tolist()
            overlap.append(set(expected.symbol.head(20)))
        top20_overlap=len(overlap[0]&overlap[1])
    else:
        assert capture['source_failed']>0 or not capture['feature_eligible']
        assert not list((ROOT/base).glob('*ranking*'))
        top20_overlap=None
    prior=saved('reports_v3/asr_v53/preservation_verification.json')
    for name,digest in prior['checked_sha256'].items():assert sha(ROOT/name)==digest,name
    result=dict(status='PASS_CAPTURE_AND_SHARED_INPUT_RECONCILED' if capture['capture_complete'] else 'PASS_BLOCKED_CAPTURE_RECONCILED',
        registration_commit=commit,signal_date=DAY,capture_complete=capture['capture_complete'],
        requested=len(requested),source_success=capture['source_success'],source_failed=capture['source_failed'],
        feature_eligible=capture['feature_eligible'],bars_independently_reconciled=checked,
        all_eligible_features_recomputed=matrix is not None,both_rankings_recomputed=matrix is not None,
        diagnostic_subset_published=diagnostic is not None,diagnostic_is_complete_primary_cohort=False,
        top20_overlap_count=top20_overlap,http_requests=len(http),http_with_response=sum('file' in r for r in http),
        evidence_files_checked=len(capture['evidence_sha256']),reason_counts=dict(Counter(r['reason'] or 'FEATURE_ELIGIBLE' for r in rows)),
        old_files_preserved=prior['checked_file_count'],new_market_replay=False,qualified_win_rate=None,
        source_units='volume hands; reported actual amount10000CNY converted toCNY; never close-times-volume',
        capture_sha256=sha(ROOT/base/'capture.json'),verifier_sha256=sha(Path(__file__)))
    with (PUB/'tencent_capture_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
