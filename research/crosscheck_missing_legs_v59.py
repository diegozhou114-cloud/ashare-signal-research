"""Check all missing exact legs against the older frozen599 archive; never replace targets."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_retrospective_v59 import committed,sha,write_new


def run():
    name='research/crosscheck_missing_legs_v59.py';committed(name)
    queue=ROOT/'reports_v3/asr_v59/unresolved_top20_legs.csv';committed(str(queue.relative_to(ROOT)))
    source=ROOT/'data_research/time_extension_v4'
    manifest=json.loads((source/'manifest.json').read_text())
    for file,digest in manifest['files'].items():assert sha(source/'bars'/file)==digest,file
    tasks=pd.read_csv(queue)
    missing=tasks[tasks.leg_status.eq('EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE')]
    unique=missing[['symbol','exact_benchmark_date']].drop_duplicates().sort_values(['symbol','exact_benchmark_date'])
    rows=[];cache={}
    for task in unique.itertuples(index=False):
        file=task.symbol+'.csv'
        row=dict(symbol=task.symbol,exact_benchmark_date=task.exact_benchmark_date,
            original_reason='EXACT_BAR_MISSING',status='OUTSIDE_OLD599_ARCHIVE',source_file=None,source_sha256=None,
            raw_open=None,volume_shares=None,st_state_verified=False,pit_state_verified=False,
            execution_verified=False,target_replaced=False)
        if file in manifest['files']:
            if file not in cache:cache[file]=pd.read_csv(source/'bars'/file).set_index('date')
            row.update(source_file=str((source/'bars'/file).relative_to(ROOT)),source_sha256=manifest['files'][file],
                       status='EXACT_DATE_ALSO_ABSENT_IN_OLD599')
            if task.exact_benchmark_date in cache[file].index:
                b=cache[file].loc[task.exact_benchmark_date]
                raw=float(b.raw_open);volume=float(b.volume_shares)
                row.update(raw_open=raw if np.isfinite(raw) else None,
                           volume_shares=volume if np.isfinite(volume) else None,
                           status='ARCHIVED_POSITIVE_PRICE_AND_VOLUME_CANDIDATE' if raw>0 and volume>0 else 'ARCHIVED_NONPOSITIVE_OR_INVALID_OBSERVATION')
        rows.append(row)
    pub=ROOT/'reports_v3/asr_v59';output=pub/'missing_legs_older_archive.csv'
    pd.DataFrame(rows).to_csv(output,index=False,mode='x')
    result=dict(generated_at=datetime.now(timezone.utc).isoformat(),status='ARCHIVED_EVIDENCE_AVAILABILITY_ONLY',
        script_sha256=sha(ROOT/name),queue_sha256=sha(queue),old_manifest_sha256=sha(source/'manifest.json'),
        missing_leg_rows=len(missing),unique_missing_symbol_dates=len(rows),
        status_counts={k:int(v) for k,v in pd.Series([r['status'] for r in rows]).value_counts().items()},
        output_file=str(output.relative_to(ROOT)),output_sha256=sha(output),
        candidate_returns_computed=False,known_nontrade_or_risk_legs_overridden=False,
        any_target_replaced=False,new_market_requests=0,qualified_win_rate=None,whole_history_net_metrics=None)
    write_new(pub/'older_archive_crosscheck.json',result);print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
