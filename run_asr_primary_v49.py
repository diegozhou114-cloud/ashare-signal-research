"""Freeze18 old-input parities, then add exactly one certified record-date overlay."""
from datetime import datetime, timezone
import json
import subprocess
import time

import pandas as pd

from asr_inputs_v35 import registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, verified_manifest
from fractional_settlement_v48 import ScenarioReplay
from run_asr_scenarios_v48 import ledger_state
from run_asr_physical_v35 import FrozenFrames
from run_asr_physical_v36 import compare_csv, normalized_csv

PUB=ROOT/'reports_v3/asr_v49'
OUT=ROOT/'data_research/asr_v49'


def checked_plan():
    name='research/asr_v49_replay_plan.json'
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',name],cwd=ROOT,text=True).strip()
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for p,h in plan['input_sha256'].items():assert sha(ROOT/p)==h,p
    assert json.loads((PUB/'source_verification.json').read_text())['status']=='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    return plan,commit


def run():
    assert not (PUB/'summary.json').exists()
    start=time.monotonic()
    plan,commit=checked_plan()
    registered_inputs();verified_manifest()
    old47=json.loads((ROOT/'reports_v3/asr_v47/summary.json').read_text())
    old48=json.loads((ROOT/'reports_v3/asr_v48/summary.json').read_text())
    for old in [old47,old48]:
        for p,h in old['output_sha256'].items():assert sha(ROOT/p)==h,p
    cases=[(47,a) for a in old47['accounts']]+[(48,a) for a in old48['accounts']]
    sessions=calendar()
    scores=pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    cash=json.loads((ROOT/'data_research/asr_v35/cash_events.json').read_text())
    added=json.loads((ROOT/'data_research/asr_v47/added_events.json').read_text())
    cash += [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed=[e for e in added if e.get('literal_mixed_coefficients')]
    factors=pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    catalog=pd.read_csv(ROOT/'reports_v3/asr_v47/event_readiness.csv')
    frames=FrozenFrames()

    def replay(old, cat):
        r=ScenarioReplay(sessions,scores,old['strategy'],old['slippage_bps'],frames,cat,cash,factors,
                         mixed_events=mixed,allocation_case=old.get('allocation_case'))
        summary,*csvs=r.run()
        summary['account']=old['account']
        state=ledger_state(r.ledger)
        if old.get('allocation_case'):
            summary.update({k:old[k] for k in ['base_account','allocation_case','scenario_conditioned_metrics','actual_allocation_verified']})
            state.update(allocation_case=old['allocation_case'],scenario_conditioned=True,actual_allocation_verified=False)
        return summary,csvs,state

    parity=[]
    for version,old in cases:
        summary,csvs,state=replay(old,catalog)
        assert summary==old,old['account']
        base=ROOT/f'data_research/asr_v{version}'
        for kind,df in zip(['equity','orders','batches','candidates'],csvs):compare_csv(df,base/f'{old["account"]}__{kind}.csv')
        assert state==json.loads((base/f'{old["account"]}__ledger.json').read_text())
        parity.append(dict(account=old['account'],reference_version=version,status='PASS',ledger_exact_match=True))
        print('OLD_PARITY',old['account'],'PASS',flush=True)
    write_new(PUB/'old_executor_parity.json',dict(status='PASS',accounts=parity))
    updated=catalog.copy()
    updated['primary_date_source_v49']=None
    review=json.loads((PUB/'source_review.json').read_text())
    assert not review['new_settlement_candidates']
    for e in review['date_overlays']:
        mask=updated.symbol.eq(e['symbol']) & updated.ex_date.eq(e['ex_date'])
        assert mask.sum()==1
        updated.loc[mask,'record_date']=e['record_date']
        updated.loc[mask,'record_date_primary_verified']=True
        updated.loc[mask,'primary_date_source_v49']=e['source_id']
    updated.to_csv(PUB/'event_readiness.csv',index=False)
    outputs,results={},[]
    for version,old in cases:
        summary,csvs,state=replay(old,updated)
        base=ROOT/f'data_research/asr_v{version}'
        boundary=min(old['first_interruption']['date'],'2013-06-06')
        for kind,df in zip(['equity','orders'],csvs[:2]):compare_csv(df,base/f'{old["account"]}__{kind}.csv',boundary)
        cols=['signal_date','symbol','rank','score']
        prior=pd.read_csv(base/f'{old["account"]}__candidates.csv',dtype=str).fillna('')
        pd.testing.assert_frame_equal(normalized_csv(csvs[3][cols]),normalized_csv(prior[cols]),check_exact=True)
        for kind,df in zip(['equity','orders','batches','candidates'],csvs):
            p=OUT/f'{old["account"]}__{kind}.csv'
            assert not p.exists();df.to_csv(p,index=False);outputs[str(p.relative_to(ROOT))]=sha(p)
        p=OUT/f'{old["account"]}__ledger.json'
        write_new(p,state);outputs[str(p.relative_to(ROOT))]=sha(p)
        results.append(summary)
        print('ACCOUNT',old['account'],summary['known_calendar_rows'],summary['first_interruption'],flush=True)
    pd.DataFrame(results).to_csv(PUB/'accounts.csv',index=False)
    for p in [PUB/'accounts.csv',PUB/'event_readiness.csv',PUB/'old_executor_parity.json']:outputs[str(p.relative_to(ROOT))]=sha(p)
    write_new(PUB/'summary.json',dict(name='asr',phase='v49-one-primary-date-overlay-common-replay',
        generated_at=datetime.now(timezone.utc).isoformat(),status='PAPER_ONLY_BLOCKED',replay_plan_commit=commit,
        source_review_commit='5d7547a',source_review_sha256=sha(PUB/'source_review.json'),
        capital_cny=200000,short_term_cap_fraction=1,sessions=len(sessions),quality_retained_instruments=3413,
        accounts=results,deterministic_accounts=12,conditional_accounts=6,full_old_18_account_parity=True,
        primary_dates_added=1,new_settlement_events=0,pure_cash_adapter_events=len(cash),mixed_adapter_events=len(mixed),
        canonical_candidate_events=len(updated),old_outputs_modified=False,probabilities=None,weighted_result=None,
        global_return_bounds=None,whole_history_net_metrics=None,qualified_win_rate=None,
        actual_allocation_verified=False,actual_broker_reconciled=False,strict_pit_qualified=False,
        model_retrained=False,parameter_search=False,new_final_holdout=False,live_trading_approved=False,
        all_six_alternatives_retained=True,new_source_requests=18,
        implementation_sha256={p:sha(ROOT/p) for p in plan['implementation_files']},output_sha256=outputs,
        elapsed_seconds=time.monotonic()-start))


if __name__=='__main__':
    try:run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json',dict(error=repr(exc)));raise
