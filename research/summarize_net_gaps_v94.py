"""Expose every net-sleeve gap, ordered by dates and identities, never by P&L."""
from collections import Counter
import gzip
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json


def run(protocol):
    spec = json.loads((ROOT/protocol).read_text())
    public = ROOT/spec['report_directory']
    summary = json.loads((public/'summary.json').read_text())
    verification = json.loads((public/'verification.json').read_text())
    assert verification['status']=='PASS_ALL_CASE_IDENTITIES_RAW_PRICES_COSTS_CASH_AND_MISSINGNESS'
    assert verification['summary_sha256']==sha(public/'summary.json')
    records = json.loads((public/'case_results.json').read_text())
    frame = pd.DataFrame(records)
    frame['year'] = frame.signal_date.str[:4]
    coverage = []
    for (bps,year),group in frame.groupby(['slippage_bps','year']):
        panel = group.pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models'])
        common = panel.dropna()
        for model in spec['models']:
            rows = group[group.model.eq(model)]
            coverage.append(dict(year=year,slippage_bps=int(bps),model=model,scheduled=len(rows),
                                 resolved=int(rows.net_return.notna().sum()),
                                 unresolved=int(rows.state.eq('UNRESOLVED_RESET_SLEEVE').sum()),
                                 immature=int(rows.state.eq('IMMATURE_H5_AT_FROZEN_END').sum()),
                                 three_way_common_resolved=len(common),
                                 conditional_common_mean_net_return=float(common[model].mean()) if len(common) else None,
                                 conditional_common_positive_sleeves=int(common[model].gt(0).sum()) if len(common) else None))
    queue, claim_ids = {}, Counter()

    def add(result,symbol,kind,reason,event_id=''):
        key = (result['signal_date'],symbol,kind,reason,event_id)
        entry = queue.setdefault(key,dict(signal_date=key[0],symbol=symbol,gap_kind=kind,reason=reason,
                                          event_id=event_id,models=set(),slippage_bps=set(),case_occurrences=0))
        entry['models'].add(result['model']);entry['slippage_bps'].add(result['slippage_bps']);entry['case_occurrences']+=1

    with gzip.open(ROOT/spec['data_directory']/'cases.jsonl.gz','rt') as stream:
        for line in stream:
            detail = json.loads(line);result = detail['result']
            for gap in result.get('uncertain_execution_inputs',[]):
                add(result,gap['symbol'],'SOURCE_INPUT',gap['reason'])
            interruption = result.get('first_interruption')
            if interruption:
                add(result,interruption.get('symbol',''),'ACCOUNT_INTERRUPTION',interruption['reason'])
            for batch in detail.get('batches',[]):
                if batch['remaining_qty']:
                    add(result,batch['symbol'],'UNSOLD_POSITION',
                        'INTERRUPTED_BEFORE_EXIT' if interruption else 'SCHEDULED_EXIT_NOT_FULLY_EXECUTED')
            for claim in detail.get('claims',[]):
                claim_ids[claim['event']['event_id']]+=1
                if not claim['active'] or not claim['paid'] or claim['remaining_qty'] or claim['locked_tax']!=claim['tax_paid']:
                    add(result,claim['event']['symbol'],'UNSETTLED_RIGHT_OR_TAX',
                        'REMAINING_ENTITLEMENT_OR_PAYMENT_OR_TAX',claim['event']['event_id'])
    rows=[]
    for key in sorted(queue):
        entry = queue[key]
        entry['models']='|'.join(sorted(entry['models']))
        entry['slippage_bps']='|'.join(map(str,sorted(entry['slippage_bps'])))
        rows.append(entry)
    for name,table in [('coverage_by_year.csv',coverage),('ordered_gap_queue.csv',rows)]:
        with (public/name).open('x') as handle:
            pd.DataFrame(table).to_csv(handle,index=False)
    write_json(public/'gap_summary.json',dict(status='ALL_CASES_GAPS_RETAINED_DATE_IDENTITY_ORDER',
               verification_sha256=sha(public/'verification.json'),queue_rows=len(rows),
               gap_kinds=dict(Counter(r['gap_kind'] for r in rows)),
               source_input_reasons=dict(Counter(r['reason'] for r in rows if r['gap_kind']=='SOURCE_INPUT')),
               v92_new_event_claim_occurrences=claim_ids['v94_sh600637_2014-07-24'],
               all_event_claim_occurrences=sum(claim_ids.values()),queue_order_uses_returns=False,
               queue_contains_research_proxies_not_certified_broker_fills=True,
               output_sha256={name:sha(public/name) for name in ['coverage_by_year.csv','ordered_gap_queue.csv']},
               external_http_requests=0,qualified_win_rate=None))
    print(json.dumps(dict(queue_rows=len(rows),gap_kinds=dict(Counter(r['gap_kind'] for r in rows)),
                         new_event_claim_occurrences=claim_ids['v94_sh600637_2014-07-24']),ensure_ascii=False))


if __name__=='__main__':
    run(sys.argv[1])
