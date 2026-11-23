"""Ordered input gaps and variable-duration coverage, without choosing winners."""
import json
from pathlib import Path
import sys

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha,write_json


def run(protocol):
    spec=json.loads((ROOT/protocol).read_text());public=ROOT/spec['report_directory']
    audit=json.loads((public/'verification.json').read_text())
    assert audit['status']=='PASS_ALL_H5_PREFIXES_RETAINED_POSITIONS_DELAYED_FILLS_CASH_AND_MISSINGNESS'
    if (public/'gap_summary.json').exists():raise FileExistsError('Preserve previous summaries')
    results=pd.DataFrame(json.loads((public/'case_results.json').read_text()))
    old_spec=json.loads((ROOT/spec['v94_protocol']).read_text())
    old=pd.DataFrame(json.loads((ROOT/old_spec['report_directory']/'case_results.json').read_text()))
    joined=results.merge(old[['signal_date','model','slippage_bps','net_return']],on=['signal_date','model','slippage_bps'],suffixes=('','_h5'),validate='one_to_one')
    delays=pd.read_csv(public/'delay_distribution.csv');gaps=pd.read_csv(public/'ordered_gap_queue.csv').fillna('')
    costs=[]
    for bps in spec['cost_scenarios_bps']:
        group=joined[joined.slippage_bps.eq(bps)];models={}
        for model in spec['models']:
            g=group[group.model.eq(model)];resolved=g[g.net_return.notna()]
            models[model]=dict(resolved_cases=len(resolved),newly_resolved=int((g.net_return.notna()&g.net_return_h5.isna()).sum()),
                old_resolved_became_unknown=int((g.net_return.isna()&g.net_return_h5.notna()).sum()),
                delayed_resolved_cases=int(resolved.extra_sessions_after_scheduled_H5.gt(0).sum()),
                longest_observed_extra_sessions=int(g.extra_sessions_after_scheduled_H5.max()),
                longest_resolved_extra_sessions=int(resolved.extra_sessions_after_scheduled_H5.max()))
        panel=group.pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models'])
        common=panel.dropna();old_panel=group.pivot(index='signal_date',columns='model',values='net_return_h5').reindex(columns=spec['models'])
        common_delays=group[group.signal_date.isin(common.index)].pivot(index='signal_date',columns='model',values='extra_sessions_after_scheduled_H5')
        fixed=common[common_delays.eq(0).all(axis=1)]
        costs.append(dict(slippage_bps=bps,scheduled_cohorts=len(panel),mature_cohorts=669,
            common_resolved=len(common),common_resolved_fraction_of_mature=len(common)/669,
            newly_common_resolved=len(common.index.difference(old_panel.dropna().index)),
            old_common_resolved=len(old_panel.dropna()),unresolved_mature_common=669-len(common),
            fixed_h5_common_resolved=len(fixed),variable_duration_common_resolved=len(common)-len(fixed),
            models=models,conditional_means_variable_duration=True,whole_history_metrics=None,qualified_win_rate=None))
    primary=gaps[gaps.slippage_bps.eq(spec['primary_cost_bps'])]
    tables={}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        g=primary[primary.stage.eq(stage)]
        table=g.groupby(['date','symbol','reason'],dropna=False).agg(
            affected_cases=('model','size'),distinct_anchors=('signal_date','nunique'),
            models=('model',lambda values:'|'.join(sorted(set(values))))).reset_index().sort_values(['date','symbol','reason'])
        table.to_csv(public/name,index=False);tables[stage]=dict(rows=len(g),unique_date_symbol_reason=len(table))
    report=dict(phase='v95a-ordered-gaps-and-variable-duration-coverage',audit_sha256=sha(public/'verification.json'),
        cost_scenarios=costs,primary_gap_stage_counts=primary.stage.value_counts().to_dict(),
        primary_source_reason_counts=primary[primary.stage.eq('SOURCE_INPUT')].reason.value_counts().to_dict(),
        primary_queues=tables,total_delay_records=len(delays),
        primary_terminal_counts=delays[delays.slippage_bps.eq(spec['primary_cost_bps'])].terminal_reason.value_counts().to_dict(),
        gap_rows_are_not_independent_missing_sources=True,unsold_positions_may_be_interrupt_consequences=True,
        variable_durations_not_fixed_H5_returns=True,continuous_account=False,new_model_fits=0,external_http_requests=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={name:sha(public/name) for name in ['source_input_queue.csv','interruption_queue.csv']})
    write_json(public/'gap_summary.json',report)
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':run(sys.argv[1])
