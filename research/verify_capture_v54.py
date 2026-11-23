"""Verify the actual stale-clock stop, complete request ledger and prior preservation."""
from datetime import datetime,timedelta
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v54'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def saved(name):return json.loads((ROOT/name).read_text())


def run():
    paths=list((PUB/'2026-11-13').glob('*/capture.json'));assert len(paths)==1
    path=paths[0];capture=json.loads(path.read_text());spec=saved('research/asr_v54_source_capture.json')
    commit=capture['registration_commit']
    committed=subprocess.check_output(['git','show','-s','--format=%cI',commit],cwd=ROOT).decode().strip()
    assert datetime.fromisoformat(committed)<datetime.fromisoformat(capture['started_at'])
    assert spec['signal_date']==capture['signal_date']=='2026-11-13'
    for name in ['research/asr_v54_source_capture.json']+list(spec['frozen_sha256']):
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in spec['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    for name,digest in capture['evidence_sha256'].items():assert sha(ROOT/name)==digest,name
    universe=json.loads(path.with_name('universe.json').read_text())
    outcomes=json.loads(path.with_name('outcomes.json').read_text())
    order=json.loads(path.with_name('request_order.json').read_text())
    expected={r['symbol'] for r in universe if r['reason'] is None}
    assert len(order)==len(outcomes)==len(expected)==len(set(order))==3052
    assert set(order)==expected and [r['symbol'] for r in outcomes]==order
    sh=sorted(s for s in expected if s.startswith('sh'));sz=sorted(s for s in expected if s.startswith('sz'))
    for index in range(min(len(sh),len(sz))):
        assert order[index*2:index*2+2]==[sh[index],sz[index]]
    assert all(r==dict(symbol=r['symbol'],attempted=False,ok=False,eligible=False,
        reason='NOT_ATTEMPTED_PREFLIGHT_OR_CIRCUIT_STOP') for r in outcomes)
    assert capture['query_calls']==1 and capture['attempted_symbols']==0 and capture['unattempted_symbols']==3052
    assert not capture['preflight_ready'] and not capture['full_pool_capture_complete'] and not capture['rankings_generated']
    assert not capture['future_returns_observed'] and not capture['model_retrained'] and not capture['parameter_search']
    assert capture['qualified_win_rate'] is None and capture['whole_history_net_metrics'] is None
    data=ROOT/'data_research/asr_v54'/capture['signal_date']/capture['run_id']
    benchmark=json.loads((data/'benchmark.json').read_text())
    assert benchmark['error_code']=='0' and len(benchmark['rows'])==450
    assert benchmark['rows'][-1][0]==capture['benchmark_last_date']=='2026-11-12'
    assert all(row[1]=='sh.000300' for row in benchmark['rows'])
    assert benchmark['adjustflag']=='3' and benchmark['query_end']=='2026-11-13'
    assert len(list(data.rglob('raw.json')))==len(list(data.rglob('hfq.json')))==0
    assert not list(path.parent.glob('*ranking*')) and not (data/'features.parquet').exists()
    http=list((data/'http').glob('http*.json'));assert len(http)==1
    receipt=json.loads(http[0].read_text())
    assert receipt['host']=='qt.gtimg.cn' and receipt['status']==200
    assert receipt['host'] not in spec['blocked_http_hosts']
    text=(ROOT/receipt['file']).read_bytes().decode('gbk')
    for value in capture['provider_clocks'].values():assert value in text
    preservation=saved('reports_v3/asr_v54/preservation_verification.json')
    for name,digest in preservation['checked_sha256'].items():assert sha(ROOT/name)==digest,name
    tests=saved('reports_v3/asr_v54/preregister_tests.json')
    assert tests['tests']==182 and tests['status']=='PASS'
    assert sha(PUB/'preregister_test_log.txt')==tests['output_sha256']
    audit=saved('reports_v3/asr_v54/failure_audit.json');assert audit['checked_waf_responses']==3435
    result=dict(status='PASS_STALE_CLOCK_STOP_AND_PRESERVATION',capture=str(path.relative_to(ROOT)),
        capture_sha256=sha(path),registration_commit=commit,requested=3052,attempted_symbols=0,
        unattempted_symbols=3052,source_failures=0,history_queries=1,http_clock_queries=1,blocked_host_queries=0,
        latest_benchmark='2026-11-12',preflight_ready=False,rankings_generated=False,new_market_replay=False,
        tests=182,old_files_preserved=preservation['checked_file_count'],waf_responses_audited=3435,
        earliest_next_run_at=(datetime.fromisoformat(capture['finished_at'])+timedelta(seconds=spec['minimum_recheck_seconds'])).isoformat(),
        same_date_attempts_remaining=spec['max_runs_per_date']-len(paths),
        source_complete_branch_actually_executed=False,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    with (PUB/'capture_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
