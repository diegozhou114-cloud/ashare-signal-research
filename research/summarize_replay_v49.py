"""Describe audited group changes without treating branches as independent samples."""
import ast
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v49'
DATA=ROOT/'data_research/asr_v49'


def saved(path):return json.loads((ROOT/path).read_text())


def run():
    summary=saved('reports_v3/asr_v49/summary.json')
    audit=saved('reports_v3/asr_v49/verification.json')
    assert audit['status']==saved('reports_v3/asr_v49/execution_causality.json')['status']=='PASS'
    for path,digest in summary['output_sha256'].items():assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest
    paths,claims,transitions,exposures=[],[],[],[]
    retained=0
    for a in summary['accounts']:
        name=a['account'];conditional=bool(a.get('allocation_case'));version=48 if conditional else 47
        before=next(r for r in saved(f'reports_v3/asr_v{version}/summary.json')['accounts'] if r['account']==name)
        ledger=saved(f'data_research/asr_v49/{name}__ledger.json')
        old=saved(f'data_research/asr_v{version}/{name}__ledger.json')
        for key in ['journal','tax_disposals']:assert ledger[key][:len(old[key])]==old[key]
        keyed={(c['event']['event_id'],c['lot_id']):c for c in ledger['claims']}
        for prior in old['claims']:
            now=keyed[(prior['event']['event_id'],prior['lot_id'])]
            assert all(prior[k]==now[k] for k in ['event','lot_id','original_qty','gross','upfront_tax','net_cash','economic_batch_id'])
            change={k:dict(before=prior[k],after=now[k]) for k in ['remaining_qty','locked_tax','tax_paid','active','paid'] if prior[k]!=now[k]}
            if change:transitions.append(dict(account=name,event_id=prior['event']['event_id'],lot_id=prior['lot_id'],changes=change))
            retained+=1
        eq=pd.read_csv(DATA/f'{name}__equity.csv',dtype=str).fillna('')
        last=eq[eq.state.eq('KNOWN_DIAGNOSTIC')].iloc[-1]
        for c in ledger['claims']:
            claims.append(dict(account=name,group='conditional' if conditional else 'deterministic',event_id=c['event']['event_id'],
                symbol=c['event']['symbol'],lot_id=c['lot_id'],original_qty=c['original_qty'],remaining_qty=c['remaining_qty'],
                initial_cash_net_cny=c['net_cash'],active=c['active'],paid=c['paid'],locked_tax_cny=c['locked_tax'],tax_paid_cny=c['tax_paid']))
        for e in saved('reports_v3/asr_v49/source_review.json')['events']:
            date=e['fields']['record_date']['value']
            row=eq[eq.date.eq(date)] if date else eq.iloc[:0]
            known=len(row)==1 and row.iloc[0].state=='KNOWN_DIAGNOSTIC'
            qty=ast.literal_eval(row.iloc[0].physical_shares).get(e['symbol'],0) if known else None
            owned=[c for c in ledger['claims'] if c['event']['symbol']==e['symbol'] and c['event']['ex_date']==e['ex_date']]
            exposures.append(dict(account=name,group='conditional' if conditional else 'deterministic',symbol=e['symbol'],ex_date=e['ex_date'],
                record_date=date,record_close_known=known,physical_qty=qty,claims=len(owned),paid_claims=sum(c['paid'] for c in owned),
                state='NO_ENTITLEMENT_ZERO_RECORD_HOLDING' if qty==0 else 'ACCOUNT_UNRESOLVED' if qty is None else 'UNKNOWN'))
        paths.append(dict(account=name,group='conditional' if conditional else 'deterministic',
            known_days_before=before['known_calendar_rows'],known_days_after=a['known_calendar_rows'],
            added_known_days=a['known_calendar_rows']-before['known_calendar_rows'],last_complete_date=last.date,
            first_interruption=a['first_interruption'],last_nav_cny=last.nav_cny,last_cash_cny=last.cash,
            tax_reserve_cny=last.dividend_tax_reserve,receivable_cny=last.dividend_receivable,
            ledger_exactly_unchanged=ledger==old,claim_rows=len(ledger['claims']),paid_claims=sum(c['paid'] for c in ledger['claims']),
            qualified_win_rate=None))
    for name,frame in [('claim_lifecycle.csv',pd.DataFrame(claims)),('reviewed_event_exposures.csv',pd.DataFrame(exposures))]:
        assert not (PUB/name).exists();frame.to_csv(PUB/name,index=False)
    result=dict(status='PASS',accounts=paths,groups=audit['groups'],prior_claim_copies_preserved=retained,
        new_claim_rows=len(claims)-retained,prior_claim_state_transitions=transitions,
        all_18_prior_journal_and_disposal_prefixes_preserved=True,actual_allocation_verified=False,
        probabilities=None,weighted_result=None,global_return_bounds=None,qualified_win_rate=None,
        deterministic_and_conditional_groups_are_separate=True,external_review=False)
    with (PUB/'account_changes.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(dict(groups=audit['groups'],retained_claims=retained,new_claims=len(claims)-retained,transitions=len(transitions)),ensure_ascii=False))


if __name__=='__main__':run()
