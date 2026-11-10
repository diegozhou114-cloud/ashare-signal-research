"""Registered expansion of announced CLOSE transfers; all unsupported cases stay."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_cash_v14 import physical_orders, connected_components, eligible_events, check_bars
from cash_settlement import number, money
from legacy_cash_v15 import LegacyCashLedger, legacy_fees

SPEC = ROOT/'research/asr_v17_share_expansion.json'
REVIEW = ROOT/'research/asr_v17_reviewed_shares.json'
PUB = ROOT/'reports_v3/asr_v17'
REGISTRATION = '09b1b51'


def checked_spec():
    original = subprocess.check_output(['git','show',REGISTRATION+':research/asr_v17_share_expansion.json'],cwd=ROOT)
    if original != SPEC.read_bytes(): raise ValueError('Changed v17 preregistration')
    spec = json.loads(original)
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def validate_scheme(event):
    if number(event['bonus_per_share']) > 0: raise ValueError('BONUS_TAX_BASIS_ALLOCATION_UNSUPPORTED')
    gross = number(event['cash_per_share'])
    if gross <= 0: raise ValueError('ZERO_CASH_TRANSFER_TAX_BASIS_UNVERIFIED')
    if (number(event['bonus_per_share']) != 0 or number(event['transfer_per_share']) <= 0 or
            not event['symbol'].startswith('sz') or not '2013-01-01' <= event['ex_date'] < '2015-08-01'):
        raise ValueError('Outside registered old cash/transfer type')
    if (number(event['announced_net_cash_per_share']) != gross*Decimal('.95') or
            number(event['announced_short_supplement_per_old_share']) != gross*Decimal('.15')):
        raise ValueError('Unsupported original-share tax basis')
    if event['credit_date'] != event['ex_date'] or event['first_trading_date'] != event['ex_date']:
        raise ValueError('Credit/listing outside supported same-ex-date scope')


def transfer_plan(orders,event):
    validate_scheme(event)
    if len(orders) != 2 or [o['side'] for o in orders] != ['buy','sell']:
        raise ValueError('Only unique full round trip supported')
    buy,sell = orders;q = number(buy['quantity']);added = q*number(event['transfer_per_share'])
    if (q <= 0 or q != int(q) or q % 100 or number(sell['quantity']) != q or
            any(o['symbol'] != event['symbol'] for o in orders) or
            not buy['date'] <= event['record_date'] < event['ex_date'] < sell['date'] or
            (pd.Timestamp(sell['date'])-pd.Timestamp(buy['date'])).days > 28):
        raise ValueError('Unsupported quantity/credit/exit/tax clocks')
    if added != int(added): raise ValueError('Fractional allocation is not certified')
    actual = deepcopy(orders);actual[1]['quantity'] = int(q+added)
    return actual,int(added)


def replay_transfer(orders,bars,sessions,event,capital,slip):
    actual,added = transfer_plan(orders,event);q = orders[0]['quantity'];symbol = event['symbol']
    component = {k:event[k] for k in ['symbol','announcement_date','record_date','ex_date','pay_date','cash_per_share',
        'announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict','primary_verified','primary_sha256']}
    component.update(event_id='v17_cash_component_'+symbol,bonus_per_share='0',transfer_per_share='0')
    ledger = LegacyCashLedger(capital,sessions,[component]);frame = bars.set_index('date');snapshots = [];credited = False
    if pd.Timestamp(event['credit_date']) not in sessions: raise ValueError('Missing credit session')
    for day in sessions:
        ledger.on_open(day)
        for o in actual:
            if o['date'] != str(day.date()): continue
            price = number(frame.loc[day,'raw_open'])*(1+(1 if o['side'] == 'buy' else -1)*number(slip)/10000)
            getattr(ledger,o['side'])(symbol,o['quantity'],price,legacy_fees(day,symbol,o['quantity'],price,o['side']))
        ledger.on_close()
        if str(day.date()) == event['credit_date']:
            if ledger.quantities(ledger.physical_lots).get(symbol) != q or len(ledger.claims) != 1:
                raise ValueError('Original entitlement position differs')
            ledger.physical_lots.append(dict(symbol=symbol,acquired=day,quantity=added))
            ledger.tax_lots.append(dict(id=len(ledger.tax_lots),symbol=symbol,acquired=day,quantity=added))
            ledger._record('announced_transfer_close',symbol=symbol,quantity=added,
                allocation_is_scenario=True,new_share_tax_age_certified=False,account_receipt_verified=False)
            credited = True
        held = ledger.quantities(ledger.physical_lots).get(symbol,0)
        snapshots.append(ledger.snapshot({symbol:frame.loc[day,'raw_close']} if held else {}))
    if not credited or any(ledger.quantities(ledger.physical_lots).values()): raise ValueError('Unclosed transfer scenario')
    if any(r['kind'] == 'tax_debit' for r in ledger.receipts): raise AssertionError('Invented tax debit')
    return dict(status='PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY',execution_orders=actual,transferred_quantity=added,
        original_entitled_quantity=q,snapshots=snapshots,receipts=ledger.receipts,final_snapshot=snapshots[-1],
        economic_pnl_cny=str(money(number(snapshots[-1]['nav_cny'])-capital)),new_share_tax_age_certified=False,
        new_share_tax_age_used_for_dividend=False,account_allocation_verified=False)


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());PUB.mkdir(exist_ok=True)
    for source in [e['source'] for e in review['events']]+review['supporting_rules']:
        if sha(ROOT/source['file']) != source['sha256']: raise ValueError('Changed primary evidence')
    old = json.loads((ROOT/'research/asr_v15_reviewed_legacy.json').read_text());terms = {(t['symbol'],t['ex_date']):t for t in old['terms']}
    reviewed = {(t['symbol'],t['ex_date']):t for t in review['events']}
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');accounts = {};bars = {};inputs = {};cases = []
    for a in sorted({t['account'] for t in spec['targets']}):
        frames = []
        for suffix in ['batches','orders']:
            name = a+'__'+suffix+'.csv';p = ROOT/'data_research/asr_v11'/name
            if sha(p) != v11['all_output_sha256'][name]: raise ValueError('Changed account')
            inputs[str(p.relative_to(ROOT))] = sha(p);frames.append(pd.read_csv(p))
        frames[1] = frames[1].assign(source_order_row=range(len(frames[1])));accounts[a] = frames
    for symbol in sorted({t['symbol'] for t in spec['targets']}):
        item = next(x for x in manifest['results'] if x['symbol'] == symbol)
        for source in [item['bars']]+item['receipts']:
            p = ROOT/'data_research/asr_v8'/source['file']
            if sha(p) != source['sha256']: raise ValueError('Changed market input')
            inputs[str(p.relative_to(ROOT))] = sha(p)
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']);bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
    for i,t in enumerate(spec['targets']):
        a,symbol = t['account'],t['symbol'];batches,orders = accounts[a];term = terms[(symbol,t['ex_date'])];r = reviewed[(symbol,t['ex_date'])]
        event = {k:term[k] for k in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share',
            'transfer_per_share','announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict']}
        event.update(credit_date=r['announced_credit_date'],first_trading_date=r['first_trading_date'],
            announcement_date=term['source']['published_date'],primary_verified=term['primary_terms_reviewed'],
            primary_sha256=term['source']['sha256'],event_id='v17_transfer_'+symbol)
        slip = next(x['slippage_bps'] for x in v11['runs'] if x['id'] == a)
        case = dict(t,case_id='target_'+str(i),initial_cash_cny=spec['capital_cny'],slippage_bps=slip,event=event,
            qualified_win_rate=None,complete_event_coverage=False,real_brokerage_reconciliation=False,account_allocation_verified=False)
        stage = 'orders'
        try:
            batch = batches[batches.batch_id == t['batch_id']].to_dict('records')
            if len(batch) != 1 or any(batch[0][k] != t[k] for k in ['symbol','entry_date','exit_date']): raise ValueError('Frozen batch mismatch')
            component = next(g for g in connected_components(batches[batches.symbol == symbol],spec['evidence_cutoff']) if t['batch_id'] in [b['batch_id'] for b in g])
            ids = [int(b['batch_id']) for b in component];case['connected_component_batch_ids'] = ids
            if ids != [t['batch_id']]: raise ValueError('Overlapping/open component outside narrow scope')
            original = physical_orders(batch,orders);case['original_orders'] = original
            if original[0]['quantity'] != t['original_quantity']: raise ValueError('Changed registered quantity')
            stage = 'scheme';validate_scheme(event)
            stage = 'entitlements';selected = eligible_events(original,catalog[catalog.symbol == symbol],{(symbol,event['ex_date']):event})
            if selected != [event]: raise ValueError('Extra/missing entitlement')
            end = max(t['exit_date'],event['pay_date']);after = calendar[calendar >= pd.Timestamp(end)]
            if after.empty: raise ValueError('Missing payment session')
            sessions = calendar[(calendar >= pd.Timestamp(t['entry_date'])) & (calendar <= after[0])]
            case['sessions'] = [str(d.date()) for d in sessions]
            stage = 'raw_bars';check_bars(original,bars[symbol],sessions)
            stage = 'transfer_replay';case.update(replay_transfer(original,bars[symbol],sessions,event,spec['capital_cny'],slip))
        except ValueError as exc: case.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
        cases.append(case)
    dump(PUB/'cases.json',cases)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',preregistration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=len(cases),event_count=spec['event_count'],
        case_counts=dict(Counter(c['status'] for c in cases)),rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        counts_by_model={m:dict(Counter(c['status'] for c in cases if c['account'].split('__')[0] == m)) for m in sorted({c['account'].split('__')[0] for c in cases})},
        independent_market_events_passed=len({(c['symbol'],c['ex_date']) for c in cases if c['status'].startswith('PASS_')}),
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,original_overdue_batches_closed=0,live_trading_approved=False,network_requests=0,
        review_sha256=sha(REVIEW),source_input_sha256=inputs,output_sha256={str(PUB.relative_to(ROOT))+'/cases.json':sha(PUB/'cases.json')},
        external_review='NOT_USED_USER_REQUEST')
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
