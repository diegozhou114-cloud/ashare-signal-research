"""Publish claim paths from audited CSV/JSON, keeping tax lots distinct."""
from decimal import Decimal as D
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_inputs_v35 import write_new

PUB = ROOT/'reports_v3/asr_v44'
DATA = ROOT/'data_research/asr_v44'


def run():
    audit = json.loads((PUB/'verification.json').read_text())
    assert audit['status'] == 'PASS'
    summary = json.loads((PUB/'summary.json').read_text())
    rows, retained = [], []
    anchor = json.loads((ROOT/'reports_v3/asr_v41/historical_netting_path.json').read_text())
    for a in summary['accounts']:
        account = a['account']
        ledger = json.loads((DATA/f'{account}__ledger.json').read_text())
        batches = pd.read_csv(DATA/f'{account}__batches.csv', dtype=str).fillna('').set_index('batch_id')
        equity = pd.read_csv(DATA/f'{account}__equity.csv', dtype=str).fillna('')
        for c in ledger['claims']:
            e, ident = c['event'], c['event']['event_id']
            journal = [r for r in ledger['journal'] if r.get('event_id') == ident]
            b = batches.loc[c['economic_batch_id']]
            credits = [r for r in journal if r['kind'] == 'MIXED_SHARE_CREDIT']
            rows.append(dict(account=account,symbol=e['symbol'],event_id=ident,record_date=e['record_date'],
                ex_date=e['ex_date'],pay_date=e['pay_date'],original_qty=c['original_qty'],
                recorded_bonus_qty=sum(r['bonus_qty'] for r in credits),
                recorded_transfer_qty=sum(r['transfer_qty'] for r in credits),
                cash_initial_net_cny=c['net_cash'],cash_paid=c['paid'],
                cash_credit_dates=';'.join(sorted({r['date'] for r in journal if r['kind'] == 'cash_dividend'})),
                original_entitlement_qty_remaining=c['remaining_qty'],locked_tax_cny=c['locked_tax'],tax_debited_cny=c['tax_paid'],
                simulated_tax_debit_dates=';'.join(sorted({r['date'] for r in journal if r['kind'] == 'SIMULATED_TAX_DEBIT'})),
                batch_id=c['economic_batch_id'],physical_exit_date=b['exit_date'],batch_state=b['state'],
                net_pnl_cny=b['net_pnl_cny'],actual_broker_reconciled=False,
                tax_lot_id=c['lot_id'],tax_acquired=ledger['tax_lots'][c['lot_id']]['acquired']))
        if a['strategy'] == 'asr':
            old = next(r for r in anchor['accounts'] if r['account'] == account)
            claims = [c for c in ledger['claims'] if c['event']['symbol'] == 'sz000799']
            last = equity[equity.state.eq('KNOWN_DIAGNOSTIC')].iloc[-1]
            old_claim_ids = {(c['event']['event_id'],c['lot_id']) for c in claims}
            assert len(old_claim_ids) == len(claims)
            retained.append(dict(account=account,previous_audited_anchor=old,current_as_of=last.date,
                original_entitlement_qty_remaining=sum(c['remaining_qty'] for c in claims),
                pending_tax_reserve_cny=last.dividend_tax_reserve,net_pnl_cny=None,
                new_tax_disposal=any(r['event_id'] == 'v19_sz000799_2013-04-26' for r in ledger['tax_disposals']),
                lot_states=[dict(tax_lot_id=c['lot_id'],original_qty=c['original_qty'],remaining_qty=c['remaining_qty'],
                    locked_tax_cny=c['locked_tax'],tax_paid_cny=c['tax_paid'],batch_id=c['economic_batch_id'],
                    batch_net_pnl_cny=batches.loc[c['economic_batch_id'],'net_pnl_cny'] or None) for c in claims],
                actual_broker_reconciled=False))
    frame = pd.DataFrame(rows)
    assert len(frame) == audit['totals']['claims'] and int(frame.cash_paid.sum()) == audit['totals']['paid_claims']
    prior = pd.read_csv(ROOT/'reports_v3/asr_v43/historical_claim_lifecycle.csv', dtype=str).fillna('')
    keys = set(zip(prior.account, prior.event_id, prior.tax_lot_id))
    normalized = frame.astype(str).replace('None', '')
    old_rows = normalized[[tuple(r) in keys for r in normalized[['account','event_id','tax_lot_id']].itertuples(index=False,name=None)]]
    evolving = {'cash_paid','cash_credit_dates','original_entitlement_qty_remaining','locked_tax_cny',
                'tax_debited_cny','simulated_tax_debit_dates','physical_exit_date','batch_state','net_pnl_cny'}
    fixed = [c for c in prior.columns if c not in evolving]
    pd.testing.assert_frame_equal(old_rows[fixed].reset_index(drop=True), prior[fixed], check_exact=True)
    transitions = []
    for before,after in zip(prior.to_dict('records'),old_rows.to_dict('records')):
        changes = {k:dict(before=before[k],after=after[k]) for k in evolving if before[k] != after[k]}
        if changes:
            transitions.append(dict(account=before['account'],event_id=before['event_id'],tax_lot_id=before['tax_lot_id'],changes=changes))
    # Every prior receipt/disposal remains an exact ordered prefix of the extended ledger.
    for a in summary['accounts']:
        name = a['account']+'__ledger.json'
        before = json.loads((ROOT/'data_research/asr_v43'/name).read_text())
        after = json.loads((DATA/name).read_text())
        for key in ['journal','tax_disposals']:
            assert after[key][:len(before[key])] == before[key], (a['account'],key)
    write_new(PUB/'claim_transitions.json',dict(status='PASS',prior_claims=len(prior),
        static_entitlements_preserved=True,prior_journal_and_disposal_prefixes_preserved=True,
        transitions=transitions,actual_broker_reconciled=False,qualified_win_rate=None))
    target = PUB/'historical_claim_lifecycle.csv'
    assert not target.exists()
    frame.to_csv(target,index=False)
    write_new(PUB/'retained_asr_netting_path.json',dict(status='PASS',accounts=retained,
        previous_claim_identities_preserved=len(prior),new_claims=len(frame)-len(prior),
        changed_prior_claims=len(transitions),
        scope='Same event across costs is not independent issuer evidence. Journal dates are simulated; tax-lot and economic-batch identities remain distinct.',
        qualified_win_rate=None))
    print('PASS:',len(frame),'claims;',len(prior),'prior identities preserved;',len(transitions),'state transitions;ASR tax lot states reported without a required outcome')


if __name__ == '__main__':
    run()
