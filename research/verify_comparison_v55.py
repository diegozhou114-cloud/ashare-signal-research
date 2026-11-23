"""Independently verify the first sealed, still-immature forward comparison."""
from datetime import datetime, time
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v55'
LOCAL=ZoneInfo('Asia/Shanghai')


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads((ROOT/path).read_text())
def git_bytes(commit,name):return subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
def write(path,value):
    with path.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    spec=load('research/asr_v55_comparison.json')
    registration='cb0f405';seal='6b3c708'
    assert git_bytes(registration,'research/asr_v55_comparison.json')==(ROOT/'research/asr_v55_comparison.json').read_bytes()
    for name,digest in spec['frozen_sha256'].items():
        assert sha(ROOT/name)==digest,name
        if not name.startswith('data_research/'):assert git_bytes(registration,name)==(ROOT/name).read_bytes(),name
    tests=load('reports_v3/asr_v55/preregister_tests.json')
    assert tests['tests']==196 and tests['synthetic_new_tests']==14 and tests['status']=='PASS'
    assert sha(PUB/'preregister_test_log.txt')==tests['output_sha256']
    assert 'Ran 196 tests' in (PUB/'preregister_test_log.txt').read_text()

    directory=PUB/'signals/2026-11-13__diagnostic_subset'
    record=load(str((directory/'record.json').relative_to(ROOT)))
    assert len(list((PUB/'signals').glob('*/record.json')))==1
    for path in directory.iterdir():assert git_bytes(seal,str(path.relative_to(ROOT)))==path.read_bytes(),path
    assert record['scope']=='diagnostic_subset' and record['candidates']==1252
    assert record['comparison_registration_commit'].startswith(registration)
    assert record['comparison_spec_sha256']==sha(ROOT/'research/asr_v55_comparison.json')
    generated=datetime.fromisoformat(record['source_generated_at'])
    registered=datetime.fromisoformat(record['registered_at'])
    committed=datetime.fromisoformat(subprocess.check_output(['git','show','-s','--format=%cI',seal],cwd=ROOT).decode().strip())
    assert generated<=registered<=committed
    for clock in [generated,registered,committed]:
        local=clock.astimezone(LOCAL)
        assert local.date().isoformat()==record['signal_date'] and local.time()>=time(15,10)
    assert sha(directory/'source_capture.json')==record['source_capture_sha256']==sha(ROOT/record['source_capture'])
    assert sha(ROOT/record['source_spec'])==record['source_spec_sha256']
    matrix_path=ROOT/record['common_input']['file']
    assert sha(matrix_path)==record['common_input']['sha256']
    matrix=pd.read_parquet(matrix_path)
    assert len(matrix)==1252 and matrix.symbol.str.startswith('sh').all() and not matrix.symbol.duplicated().any()
    frames={}
    for model,row in record['rankings'].items():
        path=ROOT/row['file'];assert sha(path)==row['sha256']
        bundle_path=ROOT/spec['models'][model]['file']
        assert sha(bundle_path)==spec['model_sha256'][model]==record['model_sha256'][model]
        bundle=joblib.load(bundle_path);columns=bundle['features']
        assert len(columns)==66 and all(matrix[c].dtype==np.dtype('float32') for c in columns)
        predicted=bundle['model'].predict(matrix[columns])
        expected=matrix[['symbol']].assign(score=predicted).sort_values(['score','symbol'],ascending=[False,True])
        actual=pd.read_csv(path);frames[model]=actual
        assert actual.symbol.tolist()==expected.symbol.tolist() and actual.date.eq(record['signal_date']).all()
        np.testing.assert_allclose(actual.score,expected.score,rtol=1e-12,atol=1e-14)
    assert set(frames)=={'asr','ridge'}
    assert set(frames['asr'].symbol)==set(frames['ridge'].symbol)==set(matrix.symbol)

    market_path=PUB/'observations/8294a971297904dfab878d5055a05bbf734bb5f8b362b85028fc6b5d10fc36c4.json'
    market=json.loads(market_path.read_text());source=load(market['source_capture'])
    assert sha(ROOT/market['source_capture'])==market['source_capture_sha256']
    assert market['observed_at']==source['finished_at'] and datetime.fromisoformat(market['observed_at'])<generated
    benchmark=ROOT/market['benchmark']['file'];assert sha(benchmark)==market['benchmark']['sha256']
    payload=json.loads(benchmark.read_text());rows=payload['rows'] if isinstance(payload,dict) else payload
    sessions=[str(r[0]) for r in rows]
    assert sessions==sorted(set(sessions))==market['sessions']
    assert sessions[-1]==market['asof_session']==record['signal_date']=='2026-11-13'
    expected_bars={r['symbol']:{'file':r['bars_file'],'sha256':r['bars_sha256']}
                   for r in load(str(Path(market['source_capture']).with_name('outcomes.json'))) if r['ok']}
    assert market['bars']==expected_bars and len(expected_bars)==1339
    for row in expected_bars.values():
        assert source['evidence_sha256'][row['file']]==row['sha256']==sha(ROOT/row['file'])

    evaluations=list((PUB/'evaluations').glob('*/evaluation.json'));assert len(evaluations)==1
    evaluation_path=evaluations[0];evaluation=json.loads(evaluation_path.read_text())
    records={str((directory/'record.json').relative_to(ROOT)):sha(directory/'record.json')}
    key=hashlib.sha256(json.dumps(dict(records=records,market_sha256=sha(market_path),
        spec_sha256=sha(ROOT/'research/asr_v55_comparison.json')),sort_keys=True).encode()).hexdigest()
    assert evaluation_path.parent.name==key and evaluation['signal_record_sha256']==records
    assert evaluation['market_sha256']==sha(market_path) and evaluation['spec_sha256']==sha(ROOT/'research/asr_v55_comparison.json')
    assert evaluation['primary_schedule']==dict(anchor=None,scheduled=[],missing_signals=[],primary_captured_days=0)
    assert len(evaluation['signals'])==1
    result=evaluation['signals'][0]
    assert result['scope']=='diagnostic_subset' and result['candidates']==1252
    assert result['status']=='WAIT_FUTURE_SESSIONS' and result['future_sessions_observed']==result['quoted_targets_ready']==0
    assert result['entry_date'] is result['exit_date'] is None
    assert sha(ROOT/result['targets_file'])==result['targets_sha256']
    targets=load(result['targets_file']);assert set(targets)==set(matrix.symbol)
    for target in targets.values():
        assert target==dict(status='WAIT_FUTURE_SESSIONS',entry_date=None,exit_date=None,future_sessions_observed=0,
            hfq_open_return_5=None,raw_open_return_5=None,execution_status='UNRESOLVED',qualified_win_rate=None)
    diagnostics=result['quote_prediction_diagnostics']
    assert diagnostics['paired_top_k_quotes_ready'] is False and diagnostics['paired_asr_minus_ridge_mean_quote_return'] is None
    for model in ['asr','ridge']:
        assert diagnostics['models'][model]==dict(selected_count=20,selected_quote_targets_ready=0,
            top_k_mean_hfq_quote_return=None,top_k_positive_hfq_quote_fraction=None,all_candidate_spearman=None)
    for obj in [evaluation,diagnostics,record]:
        assert obj['qualified_win_rate'] is obj['whole_history_net_metrics'] is None
    assert evaluation['status']=='PAPER_ONLY_BLOCKED' and evaluation['model_promotion_allowed'] is False
    for field in ['new_market_replay','model_retrained','parameter_search']:assert evaluation[field] is False

    source_spec=load('research/asr_v54_source_capture.json')
    runs=sorted((ROOT/'reports_v3/asr_v54/2026-11-13').glob('*/capture.json'));assert len(runs)==2
    first,second=[json.loads(p.read_text()) for p in runs]
    assert first['benchmark_last_date']=='2026-11-12' and first['query_calls']==1
    assert (datetime.fromisoformat(second['started_at'])-datetime.fromisoformat(first['finished_at'])).total_seconds()>=source_spec['minimum_recheck_seconds']
    assert second['login']['code']=='10002007' and second['failure']=='ValueError: Baostock login failed'
    assert second['query_calls']==second['attempted_symbols']==second['source_success']==second['feature_eligible']==0
    assert second['requested']==second['unattempted_symbols']==3052
    for field in ['preflight_ready','full_pool_capture_complete','rankings_generated','new_market_replay','future_returns_observed']:
        assert second[field] is False
    outcomes=load(str(runs[1].with_name('outcomes.json').relative_to(ROOT)))
    assert len(outcomes)==3052 and all(not r['attempted'] and not r['ok'] for r in outcomes)
    for capture in [first,second]:
        for name,digest in capture['evidence_sha256'].items():assert sha(ROOT/name)==digest,name
    assert not list((ROOT/'reports_v3/asr_v54/2026-11-13').glob('complete_signal.json'))

    # Real duplicate/budget-denial invocations must stop without changing any prior evidence.
    before={str(p.relative_to(ROOT)):sha(p) for p in list((PUB/'signals').rglob('*'))+
        list((PUB/'observations').rglob('*'))+list((PUB/'evaluations').rglob('*'))+
        list((ROOT/'reports_v3/asr_v54/2026-11-13').rglob('*')) if p.is_file()}
    for label,command,message in [
        ('duplicate_guard',['asr_comparison_v55.py','evaluate','--market',str(market_path.relative_to(ROOT))],'FileExistsError'),
        ('budget_guard',['asr_forward_baostock_v54.py'],'Preregistered daily attempt budget exhausted')]:
        process=subprocess.run([sys.executable,*command],cwd=ROOT,capture_output=True,text=True)
        assert process.returncode!=0 and message in process.stderr,(label,process.stdout,process.stderr)
        with (PUB/(label+'_log.txt')).open('x') as f:f.write(process.stdout+process.stderr)
    after={name:sha(ROOT/name) for name in before};assert before==after
    assert len(list((ROOT/'reports_v3/asr_v54/2026-11-13').glob('*/capture.json')))==2
    assert len(list((PUB/'evaluations').glob('*')))==1
    write(PUB/'comparison_verification.json',dict(status='PASS_IMMATURE_SEALED_COMPARISON',
        candidates=1252,shared_causal_features=66,observation_source_symbols=1339,ranking_models_recomputed=2,
        signal_generation_time=generated.isoformat(),signal_registration_time=registered.isoformat(),signal_seal_commit=seal,
        future_sessions_observed=0,quoted_targets_ready=0,primary_captured_days=0,
        duplicate_evaluation_blocked=True,daily_source_budget_exhausted=True,source_attempts_remaining=0,
        second_check_history_queries=0,second_check_unattempted_symbols=3052,
        old_signal_and_evaluation_files_unchanged=True,tests=196,new_market_replay=False,
        qualified_win_rate=None,whole_history_net_metrics=None,verifier_sha256=sha(Path(__file__))))
    print('PASS: 1252 sealed pending targets; two frozen rankings recomputed; duplicate and source-budget guards enforced')


if __name__=='__main__':run()
