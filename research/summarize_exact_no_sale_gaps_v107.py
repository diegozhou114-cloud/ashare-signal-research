"""Post-result descriptive queues only; no selection or model fitting."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
PUBLIC=ROOT/'reports_v3/asr_v107/exact_opening_no_sale_20261118'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    assert not (PUBLIC/'gap_summary.json').exists()
    audit=json.loads((PUBLIC/'verification.json').read_text())
    assert audit['status']=='PASS_15_AUDITED_OPENING_FACTS_ORIGINAL_REJECTED_SELLS_AND_6030_ECONOMIC_TRACES'
    for name,h in audit['output_sha256'].items():assert sha(PUBLIC/name)==h
    gaps=pd.read_csv(PUBLIC/'ordered_gap_queue.csv').fillna('')
    primary=gaps[gaps.slippage_bps.eq(10)]
    outputs=[];counts={}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part=primary[primary.stage.eq(stage)]
        rows=[]
        for (day,symbol,reason),group in part.groupby(['date','symbol','reason']):
            rows.append(dict(date=day,symbol=symbol,reason=reason,affected_case_rows=len(group),
                signal_dates='|'.join(sorted(set(group.signal_date))),models='|'.join(sorted(set(group.model)))))
        path=PUBLIC/name
        if path.exists():raise FileExistsError(path)
        frame=pd.DataFrame(rows).sort_values(['date','symbol','reason'])
        frame.to_csv(path,index=False);outputs.append(path)
        counts[stage]=dict(primary_case_rows=len(part),unique_date_symbol_reason=len(frame))
    years=pd.read_csv(PUBLIC/'coverage_by_year.csv')
    source=primary[primary.stage.eq('SOURCE_INPUT')]
    by_symbol=source.groupby('symbol').agg(first_date=('date','min'),last_date=('date','max'),case_rows=('date','size'),
        dates=('date','nunique')).reset_index().sort_values(['first_date','symbol'])
    path=PUBLIC/'source_symbol_queue.csv'
    if path.exists():raise FileExistsError(path)
    by_symbol.to_csv(path,index=False);outputs.append(path)
    summary=dict(phase='v107-descriptive-remaining-gaps',generated_at=datetime.now(timezone.utc).isoformat(),
        source_sha256=sha(PUBLIC/'ordered_gap_queue.csv'),audit_sha256=sha(PUBLIC/'verification.json'),
        summarizer_sha256=sha(Path(__file__)),primary_slippage_bps=10,stage_counts=primary.groupby('stage').size().to_dict(),
        distinct_queue_counts=counts,year_coverage_primary=years[years.slippage_bps.eq(10)].to_dict('records'),
        remaining_source_symbols=int(source.symbol.nunique()),queue_order='date, symbol, reason; not return or apparent profitability',
        missing_bars_are_not_proven_provider_outages=True,post_result_descriptive_only=True,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={p.name:sha(p) for p in outputs})
    with (PUBLIC/'gap_summary.json').open('x') as out:json.dump(summary,out,ensure_ascii=False,indent=2);out.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k!='year_coverage_primary'},ensure_ascii=False))


if __name__=='__main__':run()
