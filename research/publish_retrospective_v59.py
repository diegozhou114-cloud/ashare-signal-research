"""Publish audited tables, every paired cohort and a return-independent evidence queue."""
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_retrospective_v59 import MODELS,sha,write_new


def run():
    pub=ROOT/'reports_v3/asr_v59'
    verified=json.loads((pub/'verification.json').read_text())
    assert verified['targets_independently_recomputed']==1412441
    report=json.loads((pub/'quotes/diagnostics.json').read_text())
    spec=json.loads((ROOT/'research/asr_v59_retrospective.json').read_text())
    manifest=json.loads((pub/'scoring/manifest.json').read_text())
    annual=[]
    for year,row in report['annual'].items():
        annual.append(dict(year=int(year),mature=row['mature_cohorts'],common_ready=row['common_ready_cohorts'],
            unresolved=row['unresolved_mature_cohorts'],candidate_higher_than_asr=row['ready_cohort_candidate_higher_counts']['asr'],
            candidate_higher_than_ridge=row['ready_cohort_candidate_higher_counts']['ridge']))
    pd.DataFrame(annual).to_csv(pub/'annual_coverage_and_conditional_counts.csv',index=False,mode='x')
    cohorts=[]
    for row in report['cohorts']:
        flat={k:row[k] for k in ['date','candidates','mature','status','candidate_minus_asr_mean_hfq_quote_return',
                                   'candidate_minus_ridge_mean_hfq_quote_return']}
        for model,metrics in row['models'].items():
            for key,value in metrics.items():flat[model+'__'+key]=value
        cohorts.append(flat)
    frame=pd.DataFrame(cohorts);frame.to_csv(pub/'all_scheduled_cohorts.csv',index=False,mode='x')
    scores=pd.read_parquet(ROOT/manifest['scores_file']);targets=pd.read_parquet(ROOT/report['target_file'])
    joined=scores.merge(targets,on=['date','symbol'],validate='one_to_one')
    groups={d:g for d,g in joined.groupby('date')}
    benchmark=pd.read_csv(ROOT/spec['benchmark'],parse_dates=['date'])
    calendar=pd.DatetimeIndex(benchmark.date[benchmark.date.between(spec['evaluation_start'],spec['cutoff'])])
    sources={r['symbol']:r['bars'] for r in json.loads((ROOT/spec['bars_manifest']).read_text())['results'] if r['ok']}
    bars={};queue=[];affected=set()
    for cohort in report['cohorts']:
        if not cohort['mature'] or cohort['status']=='ALL_THREE_TOP_K_QUOTES_READY':continue
        day=pd.Timestamp(cohort['date']);rows=groups[day];selected={}
        for model in MODELS:
            for symbol in rows.sort_values([model,'symbol'],ascending=[False,True]).symbol.head(20):
                selected.setdefault(symbol,[]).append(model)
        keyed=rows.set_index('symbol');pos=calendar.get_loc(day)
        for symbol,models in sorted(selected.items()):
            outcome=keyed.loc[symbol]
            if pd.notna(outcome.hfq_open_return_5):continue
            affected.add((cohort['date'],symbol))
            if symbol not in bars:
                source=sources[symbol];path=ROOT/spec['feature_root']/source['file']
                assert sha(path)==source['sha256'];bars[symbol]=pd.read_parquet(path).set_index('date')
            for leg,leg_day in [('entry',calendar[pos+1]),('exit',calendar[pos+6])]:
                evidence=bars[symbol]
                if leg_day not in evidence.index:
                    status='EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE'
                else:
                    b=evidence.loc[leg_day]
                    if not b.source_row_valid:status='INVALID_SOURCE_LEG'
                    elif b.volume<=0 or b.is_suspended:status='KNOWN_NO_TRADE_NEEDS_EXECUTION_POLICY'
                    elif b.is_st:status='KNOWN_RISK_WARNING_NEEDS_EXECUTION_POLICY'
                    elif not np.isfinite([b.open,b.raw_open]).all() or min(b.open,b.raw_open)<=0:status='INVALID_PRICE'
                    else:status='QUOTE_PRESENT_EXECUTION_UNVERIFIED'
                queue.append(dict(signal_date=cohort['date'],symbol=symbol,selected_by='|'.join(models),leg=leg,
                    exact_benchmark_date=leg_day.strftime('%Y-%m-%d'),target_status=outcome.status,leg_status=status,
                    source_file=sources[symbol]['file'],source_sha256=sources[symbol]['sha256']))
    queue=sorted(queue,key=lambda q:(q['signal_date'],q['symbol'],q['leg']))
    pd.DataFrame(queue).to_csv(pub/'unresolved_top20_legs.csv',index=False,mode='x')
    result=dict(status='READ_ONLY_EVIDENCE_TASKS_NOT_PRICE_REPLACEMENTS',affected_signal_symbol_pairs=len(affected),
        selected_leg_rows=len(queue),leg_status_counts=dict(Counter(q['leg_status'] for q in queue)),
        affected_primary_cohorts=report['all_cohorts']['unresolved_mature_cohorts'],
        ordering='signal_date, symbol, leg; no scores, returns or model advantage used to prioritize',
        bars_changed=False,old_results_changed=False,missing_legs_assumed_suspended=False,
        returns_imputed=False,qualified_win_rate=None)
    write_new(pub/'evidence_queue_summary.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
