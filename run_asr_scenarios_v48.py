"""Reproduce12 frozen accounts, then retain all6 registered allocation scenarios."""
from datetime import datetime, timezone
import json
import subprocess
import time

import pandas as pd

from asr_inputs_v35 import registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, verified_manifest
from fractional_settlement_v48 import ASSUMPTION, TARGET, ScenarioReplay
from run_asr_physical_v35 import FrozenFrames, json_value
from run_asr_physical_v36 import compare_csv, normalized_csv

PUB = ROOT/'reports_v3/asr_v48'
OUT = ROOT/'data_research/asr_v48'
OLD = ROOT/'data_research/asr_v47'
PROTOCOL = 'research/asr_v48_next_step_protocol.json'


def ledger_state(ledger):
    return json_value(dict(journal=ledger.receipts,claims=ledger.claims,physical_lots=ledger.physical_lots,
        tax_lots=ledger.tax_lots,tax_disposals=ledger.tax_disposals,last_cash=ledger.cash,
        last_ledger_session=ledger.day,last_session_closed=ledger.closed))


def checked_plan():
    name = 'research/asr_v48_replay_plan.json'
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',name],cwd=ROOT,text=True).strip()
    assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    plan = json.loads((ROOT/name).read_text())
    for p,h in plan['input_sha256'].items():
        assert sha(ROOT/p) == h,p
    assert (ROOT/PROTOCOL).read_bytes() == subprocess.check_output(['git','show','196ef70:'+PROTOCOL],cwd=ROOT)
    return plan,commit


def run():
    assert not (PUB/'summary.json').exists()
    started = time.monotonic()
    plan,plan_commit = checked_plan()
    registered_inputs();verified_manifest()
    protocol = json.loads((ROOT/PROTOCOL).read_text())
    old_summary = json.loads((ROOT/'reports_v3/asr_v47/summary.json').read_text())
    for p,h in old_summary['output_sha256'].items():
        assert sha(ROOT/p) == h,p
    sessions = calendar()
    scores = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    cash = json.loads((ROOT/'data_research/asr_v35/cash_events.json').read_text())
    added = json.loads((OLD/'added_events.json').read_text())
    cash += [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in added if e.get('literal_mixed_coefficients')]
    catalog = pd.read_csv(ROOT/'reports_v3/asr_v47/event_readiness.csv')
    factors = pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    target = next(e for e in mixed if e['event_id'] == TARGET)
    frames,parity = FrozenFrames(),[]
    for old in old_summary['accounts']:
        r = ScenarioReplay(sessions,scores,old['strategy'],old['slippage_bps'],frames,catalog,cash,factors,mixed_events=mixed)
        summary,equity,orders,batches,candidates = r.run()
        assert summary == {k:v for k,v in old.items() if k != 'account'},old['account']
        for kind,df in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
            compare_csv(df,OLD/f'{old["account"]}__{kind}.csv')
        assert ledger_state(r.ledger) == json.loads((OLD/f'{old["account"]}__ledger.json').read_text())
        parity.append(dict(account=old['account'],status='PASS',known_days=old['known_calendar_rows'],
                           full_calendar_rows=len(equity),ledger_exact_match=True))
        print('OLD_INPUT_PARITY',old['account'],'PASS',flush=True)
    write_new(PUB/'old_executor_parity.json',dict(status='PASS',allocation_case=None,accounts=parity))
    OUT.mkdir(parents=True,exist_ok=True)
    outputs,results = {},[]
    for registered in protocol['scope']['accounts']:
        old = next(a for a in old_summary['accounts'] if a['account'] == registered['account'])
        for qty in registered['conservative_integer_alternatives']:
            name = registered['account']+'__transfer'+str(qty)
            assumption = dict(event_id=TARGET,original_qty=registered['observed_partial_session_old_shares'],
                transfer_qty=qty,primary_sha256=target['primary_sha256'],source_review_sha256=target['source_review_sha256'],
                protocol_sha256=sha(ROOT/PROTOCOL),assumption_kind=ASSUMPTION,actual_allocation_verified=False)
            r = ScenarioReplay(sessions,scores,'asr',old['slippage_bps'],frames,catalog,cash,factors,
                               mixed_events=mixed,allocation_case=assumption)
            summary,equity,orders,batches,candidates = r.run()
            summary.update(account=name,base_account=old['account'],allocation_case=assumption,
                scenario_conditioned_metrics=True,actual_allocation_verified=False)
            compare_csv(equity,OLD/f'{old["account"]}__equity.csv','2013-05-27')
            compare_csv(orders,OLD/f'{old["account"]}__orders.csv','2013-05-28')
            prior = pd.read_csv(OLD/f'{old["account"]}__candidates.csv',dtype=str).fillna('')
            cols = ['signal_date','symbol','rank','score']
            pd.testing.assert_frame_equal(normalized_csv(candidates[cols]),normalized_csv(prior[cols]),check_exact=True)
            for kind,df in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
                p = OUT/f'{name}__{kind}.csv'
                assert not p.exists();df.to_csv(p,index=False)
                outputs[str(p.relative_to(ROOT))] = sha(p)
            p = OUT/f'{name}__ledger.json'
            write_new(p,ledger_state(r.ledger) | dict(allocation_case=assumption,
                scenario_conditioned=True,actual_allocation_verified=False))
            outputs[str(p.relative_to(ROOT))] = sha(p)
            results.append(summary)
            print('SCENARIO',name,json.dumps(summary),flush=True)
    assert len(results) == sum(len(a['conservative_integer_alternatives']) for a in protocol['scope']['accounts']) == 6
    pd.DataFrame(results).to_csv(PUB/'accounts.csv',index=False)
    for p in [PUB/'accounts.csv',PUB/'old_executor_parity.json']:
        outputs[str(p.relative_to(ROOT))] = sha(p)
    write_new(PUB/'summary.json',dict(name='asr',phase='v48-conditional-integer-allocation-scenarios',
        generated_at=datetime.now(timezone.utc).isoformat(),status='PAPER_ONLY_BLOCKED',
        protocol_commit='196ef70',replay_plan_commit=plan_commit,capital_cny=200000,short_term_cap_fraction=1,
        original_deterministic_replay='reports_v3/asr_v47/summary.json',original_deterministic_modified=False,
        full_old_12_account_parity=True,all_registered_alternatives_retained=True,accounts=results,
        scenario_accounts=6,base_cost_accounts=3,probabilities=None,weighted_result=None,
        global_return_bounds=None,whole_history_net_metrics=None,qualified_win_rate=None,
        actual_allocation_verified=False,actual_broker_reconciled=False,strict_pit_qualified=False,
        model_retrained=False,parameter_search=False,new_final_holdout=False,live_trading_approved=False,
        conditional_prefixes_are_not_whole_model=True,one_issuer_event_not_six_independent_samples=True,
        sessions=len(sessions),quality_retained_instruments=3413,new_source_requests=0,
        implementation_sha256={p:sha(ROOT/p) for p in ['fractional_settlement_v48.py','run_asr_scenarios_v48.py',
            'physical_replay_v45.py','transfer_settlement_v45.py','mixed_settlement_v37.py','test_fractional_settlement_v48.py']},
        output_sha256=outputs,elapsed_seconds=time.monotonic()-started))


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json',dict(error=repr(exc)))
        raise
