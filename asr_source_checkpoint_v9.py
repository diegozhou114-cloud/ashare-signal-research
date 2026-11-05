"""Read-only checkpoint of immutable v8 per-code outcomes during serial resume."""
from datetime import datetime,timezone
import json
import uuid

import pandas as pd

from asr_reference_ingest import ROOT,dump,sha
from asr_universe_v8 import DATA,load_intervals,read_status


def run():
    identities=load_intervals();rows=[];hashes={}
    directory=ROOT/'data_research/asr_v9/source_checkpoints'/uuid.uuid4().hex[:12]
    (directory/'status').mkdir(parents=True,exist_ok=False)
    for identity in identities.to_dict('records'):
        symbol=identity['symbol'];r=read_status(symbol)
        row=dict(symbol=symbol,complete_source=False,skipped_before_evaluation=False,
                 rows=0,known_failure=False,last_error='')
        if r:
            row.update(complete_source=r['ok'],skipped_before_evaluation=r.get('skipped',False),
                rows=r.get('rows',0),known_failure=not r['ok'] and not r.get('skipped'),
                last_error=r.get('attempts',[{}])[-1].get('error','') if not r['ok'] else '')
            # Canonical status changes during resume. Copy the verified value,
            # so later checkpoints cannot invalidate this observed snapshot.
            path=directory/'status'/(symbol+'.json');dump(path,r)
            hashes[str(path.relative_to(ROOT))]=sha(path)
        rows.append(row)
    table=pd.DataFrame(rows)
    table.to_csv(directory/'coverage.csv',index=False)
    value=dict(observed_at=datetime.now(timezone.utc).isoformat(),requested=len(rows),
        complete_source_codes=int(table.complete_source.sum()),
        complete_source_rows=int(table.loc[table.complete_source,'rows'].sum()),
        skipped_before_evaluation=int(table.skipped_before_evaluation.sum()),
        known_failed_outcomes=int(table.known_failure.sum()),
        no_outcome_yet=int((~table.complete_source&~table.skipped_before_evaluation&~table.known_failure).sum()),
        strict_pit_qualified=False,full_market_replay_completed=False,
        source_sha256=sha(ROOT/'asr_source_checkpoint_v9.py'),status_sha256=hashes,
        coverage_file=str((directory/'coverage.csv').relative_to(ROOT)),coverage_sha256=sha(directory/'coverage.csv'))
    dump(directory/'checkpoint.json',value)
    pub=ROOT/'reports_v3/asr_v9';pub.mkdir(parents=True,exist_ok=True)
    table.to_csv(pub/'source_coverage_checkpoint.csv',index=False)
    public={k:v for k,v in value.items() if k!='status_sha256'}
    public['private_checkpoint_sha256']=sha(directory/'checkpoint.json')
    dump(pub/'source_checkpoint.json',public)
    print(json.dumps(public,ensure_ascii=False));return value


if __name__=='__main__':run()
