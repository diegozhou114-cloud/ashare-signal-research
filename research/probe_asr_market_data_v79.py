"""Bounded end-to-end ASR primary/controlled-backup check after bulk capture."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha,write_json
from asr_forward_v53 import current_session,feature_row
from asr_market_data import ASRDataClient


def run(spec_file):
    spec=json.loads((ROOT/spec_file).read_text())
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert subprocess.check_output(['git','show',commit+':'+spec_file],cwd=ROOT)==(ROOT/spec_file).read_bytes()
    for file,digest in spec['frozen_sha256'].items():assert sha(ROOT/file)==digest,file
    current_session(spec['end'],datetime.now(timezone.utc))
    raw=json.loads((ROOT/spec['raw_summary']).read_text())
    assert raw['source_complete']
    directory,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    directory.mkdir(parents=True,exist_ok=False);public.mkdir(parents=True,exist_ok=False)
    results=[]
    for mode in ('default_primary','controlled_primary_unavailable'):
        client=ASRDataClient(directory/mode,spec['factor_profile'])
        if mode=='controlled_primary_unavailable':
            client.router.unavailable['akshare_eastmoney']='CONTROLLED_PROBE_PRIMARY_UNAVAILABLE_NOT_A_REAL_TIMEOUT'
        result=client.fetch(spec['symbol'],spec['start'],spec['end'])
        result['probe_mode']=mode;results.append(result)
        print(json.dumps(result,ensure_ascii=False),flush=True)
    attempts=len(list(directory.rglob('http/*/request.json')))
    assert attempts<=spec['maximum_new_http_requests']==7
    differences=None
    if all(r['ok'] for r in results):
        a,b=[pd.read_parquet(r['bars']) for r in results]
        assert a.date.tolist()==b.date.tolist()
        np.testing.assert_array_equal(a[['raw_open','raw_close','raw_high','raw_low']],b[['raw_open','raw_close','raw_high','raw_low']])
        np.testing.assert_array_equal(a[['open','close','high','low']],b[['open','close','high','low']])
        fa,ra=feature_row(a,spec['end']);fb,rb=feature_row(b,spec['end'])
        assert ra is rb is None and len(fa.columns)==len(fb.columns)==66
        differences=dict(canonical_ohlc_exact=True,rows=len(a),max_amount_relative_diff=float(((a.amount-b.amount).abs()/a.amount).max()),
                         max_volume_abs_diff_hands=float((a.volume-b.volume).abs().max()),
                         max_abs_float32_feature_difference=float(np.nanmax(np.abs(fa.to_numpy()-fb.to_numpy()))))
    summary=dict(phase='v79-asr-data-entry-point-live-primary-and-controlled-live-backup',
                 registration_commit=commit,spec_sha256=sha(ROOT/spec_file),finished_at=datetime.now(timezone.utc).isoformat(),
                 results=results,actual_new_http_requests=attempts,all_paths_passed=all(r['ok'] for r in results),
                 comparison=differences,real_primary_network_timeout_observed=False,
                 controlled_primary_unavailability=True,future_returns_tested=False,qualified_win_rate=None,
                 raw_files_sha256={str(p.relative_to(directory)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
    write_json(public/'summary.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k!='raw_files_sha256'},ensure_ascii=False))


if __name__=='__main__':run(sys.argv[1])
