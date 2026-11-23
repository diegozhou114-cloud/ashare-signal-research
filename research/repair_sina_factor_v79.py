"""One separately registered cooldown recheck; preserve the failed first pass."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha,write_json
from asr_forward_v53 import current_session
from asr_sina_factors_v79 import collect_one


def run(spec_file):
    spec=json.loads((ROOT/spec_file).read_text())
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert subprocess.check_output(['git','show',commit+':'+spec_file],cwd=ROOT)==(ROOT/spec_file).read_bytes()
    for file,digest in spec['frozen_sha256'].items():assert sha(ROOT/file)==digest,file
    current_session(spec['end'],datetime.now(timezone.utc))
    old=json.loads((ROOT/spec['prior_summary']).read_text())
    missing=[r['symbol'] for r in old['records'] if not r['ok']]
    assert missing==spec['expected_missing']==['sz002756'] and old['valid']==3051
    failed=next(r for r in old['records'] if not r['ok'])
    assert failed['error_type']=='ReadTimeout'
    elapsed=(datetime.now(timezone.utc)-datetime.fromisoformat(failed['finished_at'])).total_seconds()
    assert elapsed>=spec['minimum_cooldown_seconds']==300
    assert spec['maximum_new_http_requests']==1
    directory,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    directory.mkdir(parents=True,exist_ok=False);public.mkdir(parents=True,exist_ok=False)
    fresh=collect_one(directory/missing[0],missing[0]);fresh['cached']=False
    fresh['repairs_prior_failure_sha256']=sha(ROOT/spec['prior_failure'])
    records=[fresh if r['symbol']==missing[0] and fresh['ok'] else r for r in old['records']]
    prior_directory=ROOT/spec['prior_data_directory']
    hashes={str((prior_directory/path).resolve()):digest for path,digest in old['raw_receipts_sha256'].items()}
    hashes.update({str(p.resolve()):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
    attempts=len(list(directory.rglob('http/*/request.json')));assert attempts<=1
    summary=dict(phase='v79-first-pass-factor-plus-one-transparent-cooldown-repair',
                 registration_commit=commit,spec_sha256=sha(ROOT/spec_file),end=spec['end'],
                 finished_at=datetime.now(timezone.utc).isoformat(),records=records,requested=3052,attempted=3052,
                 valid=sum(r['ok'] for r in records),cached=4,source_complete=all(r['ok'] for r in records),
                 new_http_requests=attempts,prior_first_pass_http_requests=old['new_http_requests'],
                 prior_summary_sha256=sha(ROOT/spec['prior_summary']),prior_failure_preserved=True,
                 repair_result=fresh,raw_receipts_sha256=hashes,
                 qualified_win_rate=None,new_training_runs=0,new_account_replays=0)
    write_json(public/'summary.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('records','raw_receipts_sha256')},ensure_ascii=False))


if __name__=='__main__':run(sys.argv[1])
