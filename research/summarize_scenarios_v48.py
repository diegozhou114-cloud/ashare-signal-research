"""Describe audited conditional paths; do not merge them into historical accounts."""
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v48'
DATA = ROOT/'data_research/asr_v48'


def saved(path):
    return json.loads((ROOT/path).read_text())


def run():
    summary = saved('reports_v3/asr_v48/summary.json')
    audit = saved('reports_v3/asr_v48/verification.json')
    assert audit['status'] == 'PASS'
    assert saved('reports_v3/asr_v48/execution_causality.json')['status'] == 'PASS'
    for path,digest in summary['output_sha256'].items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest() == digest,path
    rows, paths, transitions = [], [], []
    retained = 0
    fixed = ['event','lot_id','original_qty','gross','upfront_tax','net_cash','economic_batch_id']
    evolving = ['remaining_qty','locked_tax','tax_paid','active','paid']
    for account in summary['accounts']:
        name, base = account['account'], account['base_account']
        ledger = saved(f'data_research/asr_v48/{name}__ledger.json')
        before = saved(f'data_research/asr_v47/{base}__ledger.json')
        for key in ['journal','tax_disposals']:
            assert ledger[key][:len(before[key])] == before[key]
        keyed = {(c['event']['event_id'],c['lot_id']):c for c in ledger['claims']}
        for old in before['claims']:
            current = keyed[(old['event']['event_id'],old['lot_id'])]
            assert all(current[k] == old[k] for k in fixed)
            changes = {k:dict(before=old[k],after=current[k]) for k in evolving if current[k] != old[k]}
            if changes:
                transitions.append(dict(account=name,event_id=old['event']['event_id'],tax_lot_id=old['lot_id'],changes=changes))
            retained += 1
        batches = pd.read_csv(DATA/f'{name}__batches.csv',dtype=str).fillna('').set_index('batch_id')
        orders = pd.read_csv(DATA/f'{name}__orders.csv',dtype=str).fillna('')
        equity = pd.read_csv(DATA/f'{name}__equity.csv',dtype=str).fillna('')
        last = equity[equity.state.eq('KNOWN_DIAGNOSTIC')].iloc[-1]
        for claim in ledger['claims']:
            event = claim['event']
            journal = [r for r in ledger['journal'] if r.get('event_id') == event['event_id']]
            credits = [r for r in journal if r['kind'] == 'MIXED_SHARE_CREDIT']
            batch = batches.loc[claim['economic_batch_id']]
            rows.append(dict(account=name,base_account=base,assumed_transfer_qty=account['allocation_case']['transfer_qty'],
                symbol=event['symbol'],event_id=event['event_id'],tax_lot_id=claim['lot_id'],
                record_date=event['record_date'],original_qty=claim['original_qty'],
                recorded_transfer_qty=sum(r['transfer_qty'] for r in credits),cash_initial_net_cny=claim['net_cash'],
                cash_paid=claim['paid'],cash_credit_dates=';'.join(r['date'] for r in journal if r['kind']=='cash_dividend'),
                original_entitlement_qty_remaining=claim['remaining_qty'],locked_tax_cny=claim['locked_tax'],
                tax_debited_cny=claim['tax_paid'],batch_id=claim['economic_batch_id'],physical_exit_date=batch['exit_date'],
                batch_state=batch['state'],net_pnl_cny=batch['net_pnl_cny'],actual_allocation_verified=False,
                actual_broker_reconciled=False))
        target = next(c for c in ledger['claims'] if c['event']['event_id']==account['allocation_case']['event_id'])
        target_sells = orders[orders.symbol.eq('sz002385') & orders.side.eq('sell') & orders.filled_qty.ne('0')]
        paths.append(dict(account=name,base_account=base,allocation_case=account['allocation_case'],
            last_complete_date=last.date,known_days=account['known_calendar_rows'],first_interruption=account['first_interruption'],
            nav_cny=last.nav_cny,cash_cny=last.cash,all_claim_tax_reserve_cny=last.dividend_tax_reserve,
            dividend_receivable_cny=last.dividend_receivable,target_initial_cash_cny=target['net_cash'],
            target_cash_paid=target['paid'],target_original_qty=target['original_qty'],
            target_physical_shares=sum(l['quantity'] for l in ledger['physical_lots'] if l['symbol']=='sz002385'),
            target_sold_after_record=bool(target_sells.date.ge(target['event']['record_date']).any()),
            target_tax_debited_cny=target['tax_paid'],target_final_net_pnl_cny=None,
            whole_history_metrics=None,qualified_win_rate=None))
    frame = pd.DataFrame(rows)
    assert len(frame) == audit['totals']['claims']
    assert int(frame.cash_paid.sum()) == audit['totals']['paid_claims']
    assert sum((D(r['tax_debited_cny']) for r in rows),D(0)) == D(audit['totals']['tax_paid_cny'])
    target = PUB/'conditional_claim_lifecycle.csv'
    assert not target.exists()
    frame.to_csv(target,index=False)
    result = dict(status='PASS',accounts=paths,claim_rows=len(rows),prior_claim_copies_preserved=retained,
        new_conditional_claim_rows=len(rows)-retained,prior_static_terms_and_journal_prefixes_preserved=True,
        prior_claim_transitions=transitions,scenario_count=6,independent_issuer_events=1,
        actual_allocation_verified=False,probabilities=None,weighted_result=None,global_return_bounds=None,
        whole_history_metrics=None,qualified_win_rate=None,
        scope='Conditional branch lifecycle description after independent accounting. Counts repeat cost and allocation scenarios; not independent market evidence.')
    with (PUB/'conditional_paths.json').open('x') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(f'PASS: {len(paths)} conditional paths, {len(rows)} claim rows; {retained} original claim copies retained')


if __name__ == '__main__':
    run()
