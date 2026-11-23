"""Preregistered available-source subset; never promote an incomplete full-pool capture."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import joblib
import pandas as pd

from asr_forward_v53 import ROOT,sha,write_json,current_session,feature_row,score_same_input

SPEC=ROOT/'research/asr_v53_diagnostic_capture.json'


def run():
    spec=json.loads(SPEC.read_text());day=spec['signal_date']
    current_session(day,datetime.now(timezone.utc))
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(SPEC.relative_to(ROOT))],cwd=ROOT).decode().strip()
    assert SPEC.read_bytes()==subprocess.check_output(['git','show',commit+':'+str(SPEC.relative_to(ROOT))],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(ROOT/name)==digest,name
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    source_path=ROOT/spec['source_capture'];capture=json.loads(source_path.read_text())
    assert capture['registration_commit']==spec['source_registration_commit']
    assert capture['signal_date']==day and capture['future_returns_observed'] is False
    assert not capture['capture_complete'] and capture['source_failed']>0
    assert capture['failure'].startswith('ValueError: Incomplete source collection')
    for name,digest in capture['evidence_sha256'].items():assert sha(ROOT/name)==digest,name
    pub=ROOT/'reports_v3/asr_v53/diagnostic_forward'/day
    data=ROOT/'data_research/asr_v53/diagnostic_forward'/day
    if pub.exists() or data.exists():raise FileExistsError('Diagnostic date already reserved')
    pub.mkdir(parents=True,exist_ok=False);data.mkdir(parents=True,exist_ok=False)
    universe=json.loads(source_path.with_name('universe.json').read_text())
    rows=json.loads(source_path.with_name('outcomes.json').read_text())
    requested={r['symbol'] for r in universe if r['reason'] is None}
    assert len(rows)==len(requested)==len({r['symbol'] for r in rows})
    assert requested=={r['symbol'] for r in rows}
    frames=[]
    for row in rows:
        if not row['ok']:continue
        b=pd.read_parquet(ROOT/row['bars_file'])
        values,reason=feature_row(b,day)
        assert row['eligible']==(reason is None) and row['reason']==reason
        if values is not None:
            values['date'],values['symbol'],values['turnover20']=day,row['symbol'],float(b.amount.tail(20).mean())
            frames.append(values)
    assert len(frames)==capture['feature_eligible']>0
    x=pd.concat(frames,ignore_index=True).sort_values('symbol').reset_index(drop=True)
    x.to_parquet(data/'features.parquet',index=False)
    common=dict(file=str((data/'features.parquet').relative_to(ROOT)),sha256=sha(data/'features.parquet'),
        candidates=len(x),symbol_sha256=hashlib.sha256(('\n'.join(x.symbol)+'\n').encode()).hexdigest())
    bundles={name:joblib.load(ROOT/model['file']) for name,model in spec['models'].items()}
    current_session(day,datetime.now(timezone.utc))
    rankings=score_same_input(x,bundles)
    result=dict(phase='v53-prospective-source-available-subset-diagnostic',signal_date=day,
        registration_commit=commit,generated_at=datetime.now(timezone.utc).isoformat(),
        status='PAPER_ONLY_BLOCKED',scope='SOURCE_AVAILABLE_SUBSET_DIAGNOSTIC',full_pool_capture_complete=False,
        source_capture=spec['source_capture'],source_capture_sha256=sha(source_path),spec_sha256=sha(SPEC),
        listed_rows=capture['listed_rows'],main_board_rows=capture['main_board_rows'],requested=len(requested),
        source_success=capture['source_success'],source_failed=capture['source_failed'],feature_eligible=len(x),
        common_input=common,rankings={},future_returns_observed=False,qualified_win_rate=None,whole_history_net_metrics=None,
        new_market_replay=False,model_retrained=False,parameter_search=False,strict_pit_qualified=False,
        actual_broker_reconciled=False,historical_accounts_modified=False,counts_as_primary_complete_cohort=False,
        original_failed_attempts_preserved=True,scores_are_win_probabilities=False)
    for name,ranking in rankings.items():
        path=pub/(name+'_ranking.csv');ranking.to_csv(path,index=False)
        ranking.head(spec['top_k']).to_csv(pub/(name+'_top20.csv'),index=False)
        result['rankings'][name]=dict(file=str(path.relative_to(ROOT)),sha256=sha(path),candidates=len(ranking),
            common_input_sha256=common['sha256'],model_sha256=sha(ROOT/spec['models'][name]['file']))
    a,b=[set(rankings[name].symbol.head(spec['top_k'])) for name in ['asr','ridge']]
    result['top20_overlap_count']=len(a&b)
    write_json(pub/'capture.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
