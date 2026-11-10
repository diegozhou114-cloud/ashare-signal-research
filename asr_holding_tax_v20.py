"""Replay every preregistered cash association with full original components."""
from collections import Counter
from datetime import datetime,timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT,dump,sha
from asr_cash_v14 import connected_components,physical_orders,eligible_events,check_bars
from asr_settlement_v7_scenarios import scenario_fees
from legacy_cash_v15 import legacy_fees
from holding_tax_v20 import HoldingCashLedger,validate_event,regime_for,number,money
from asr_coverage_v18 import identity,counts

SPEC = ROOT/'research/asr_v20_holding_tax.json'
REVIEW = ROOT/'research/asr_v20_reviewed_tax.json'
PUB = ROOT/'reports_v3/asr_v20'
REGISTRATION = '615a32d'


def checked_spec():
    if SPEC.read_bytes() != subprocess.check_output(['git','show',REGISTRATION+':research/asr_v20_holding_tax.json'],cwd=ROOT):
        raise ValueError('Changed preregistration')
    spec = json.loads(SPEC.read_text())
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def replay(orders,bars,sessions,event,capital,slip):
    ledger = HoldingCashLedger(capital,sessions,[event]);frame = bars.set_index('date');snapshots = []
    legacy = regime_for(event['record_date']) == 'legacy'
    fees_for = legacy_fees if legacy else scenario_fees
    for day in sessions:
        ledger.on_open(day)
        for o in orders:
            if o['date'] != str(day.date()): continue
            raw = number(frame.loc[day,'raw_open'])
            p = raw*(1+(1 if o['side'] == 'buy' else -1)*number(slip)/10000)
            getattr(ledger,o['side'])(o['symbol'],o['quantity'],p,fees_for(day,o['symbol'],o['quantity'],p,o['side']))
        ledger.on_close()
        marks = {s:frame.loc[day,'raw_close'] for s,q in ledger.quantities(ledger.physical_lots).items() if q}
        snapshots.append(ledger.snapshot(marks))
    if any(ledger.quantities(ledger.physical_lots).values()): raise ValueError('Unclosed cash component')
    if any(r['kind'] == 'tax_debit' for r in ledger.receipts): raise AssertionError('Invented tax debit')
    return dict(status='PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY',snapshots=snapshots,receipts=ledger.receipts,
        final_snapshot=snapshots[-1],tax_disposals=ledger.tax_disposals,
        economic_pnl_cny=str(money(number(snapshots[-1]['nav_cny'])-capital)))


def evaluate(case,orders,bars,calendar,catalog,event):
    out = dict(case,orders=orders,events=[event]);stage = 'cash_terms'
    try:
        e = validate_event(event);out['events'] = [e]
        if regime_for(e['record_date']) == 'legacy' and e['symbol'].startswith('sh'):
            raise ValueError('SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED')
        stage = 'known_entitlements'
        if eligible_events(orders,catalog,{(e['symbol'],e['ex_date']):e}) != [e]: raise ValueError('Missing target entitlement')
        start = min(o['date'] for o in orders);end = max([o['date'] for o in orders]+[e['pay_date']])
        after = calendar[calendar >= pd.Timestamp(end)]
        if after.empty: raise ValueError('Missing payment calendar')
        sessions = calendar[(calendar >= pd.Timestamp(start))&(calendar <= after[0])]
        out['sessions'] = sessions.strftime('%Y-%m-%d').tolist();stage = 'raw_bars';check_bars(orders,bars,sessions)
        stage = 'ledger_replay';out.update(replay(orders,bars,sessions,e,case['initial_cash_cny'],case['slippage_bps']))
    except ValueError as exc: out.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
    return out


def overlay(base,cases,targets):
    out = base.copy();rows = {identity(r):i for i,r in enumerate(out.to_dict('records'))}
    allowed = {identity(t) for t in targets};seen = set()
    if len(rows) != len(base) or len(allowed) != len(targets): raise ValueError('Duplicate coverage identity')
    for c in cases:
        k = identity(c)
        if k not in allowed or k not in rows or k in seen: raise ValueError('Missing/duplicate/unregistered target')
        seen.add(k);i = rows[k]
        if c['status'] not in ['REJECTED','PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY']: raise ValueError('Unknown settlement outcome')
        state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        h = dict(version=20,artifact='reports_v3/asr_v20/cases.json',case_id=c['case_id'],mode='cohort',state=state,
            original_status=c['status'],reason=c.get('reason',''))
        history = json.loads(out.at[i,'history_json']);history.append(h)
        out.at[i,'history_json'] = json.dumps(history,ensure_ascii=False,separators=(',',':'))
        out.at[i,'state'] = state;out.at[i,'current_refs_json'] = json.dumps([h['artifact']+'#'+h['case_id']])
        out.at[i,'current_reasons_json'] = json.dumps([c['reason']] if c['status'] == 'REJECTED' else [])
    if seen != allowed: raise ValueError('Incomplete registered coverage')
    return out


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());PUB.mkdir(exist_ok=True)
    events = {(x['symbol'],x['ex_date']):x['event'] for x in review['events']}
    for r in review['events']:
        if sha(ROOT/r['source']['file']) != r['source']['sha256']: raise ValueError('Changed primary event')
    for r in review['rules']:
        if sha(ROOT/r['source']['file']) != r['source']['sha256']: raise ValueError('Changed tax rule')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());accounts = {};bars = {};cases = []
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    for account in sorted({t['account'] for t in spec['targets']}):
        frames = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+s+'.csv')) for s in ['batches','orders']]
        frames[1] = frames[1].assign(source_order_row=range(len(frames[1])));accounts[account] = frames
    for symbol in sorted({t['symbol'] for t in spec['targets']}):
        item = next(x for x in manifest['results'] if x['symbol'] == symbol)
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file'])
        bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
    for i,t in enumerate(spec['targets']):
        account,symbol = t['account'],t['symbol'];batches,orders = accounts[account]
        case = dict(t,case_id='target_'+str(i),mode='cohort',initial_cash_cny=spec['capital_cny'],
            slippage_bps=next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account),
            complete_event_coverage=False,qualified_model_win_rate=None,real_brokerage_reconciliation=False)
        try:
            target = batches[batches.batch_id.eq(t['batch_id'])].to_dict('records')
            if len(target) != 1 or any(target[0][k] != t[k] for k in ['symbol','entry_date','exit_date']): raise ValueError('Changed original target')
            component = next(g for g in connected_components(batches[batches.symbol.eq(symbol)],spec['evidence_cutoff']) if t['batch_id'] in [b['batch_id'] for b in g])
            case['batch_ids'] = [int(b['batch_id']) for b in component];converted = physical_orders(component,orders)
            if next(o['quantity'] for o in converted if o['batch_id'] == t['batch_id'] and o['side'] == 'buy') != t['original_quantity']:
                raise ValueError('Changed registered quantity')
            case = evaluate(case,converted,bars[symbol],calendar,catalog[catalog.symbol.eq(symbol)],events[(symbol,t['ex_date'])])
        except ValueError as exc: case.update(status='REJECTED',rejection_stage='order_conversion',reason=str(exc))
        cases.append(case)
    dump(PUB/'cases.json',cases)
    base = pd.read_csv(ROOT/'reports_v3/asr_v19/coverage.csv');coverage = overlay(base,cases,spec['targets']);coverage.to_csv(PUB/'coverage.csv',index=False)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',preregistration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=len(cases),event_count=len(events),
        case_counts=dict(Counter(c['status'] for c in cases)),rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        counts_by_model={m:dict(Counter(c['status'] for c in cases if c['account'].split('__')[0] == m)) for m in sorted({c['account'].split('__')[0] for c in cases})},
        coverage=counts(coverage),coverage_by_model={m:counts(g) for m,g in coverage.groupby('model')},
        source_history_references=sum(len(json.loads(h)) for h in coverage.history_json),
        complete_component_batches=sum(len(c['batch_ids']) for c in cases),multi_batch_components=sum(len(c['batch_ids']) > 1 for c in cases),
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,strict_pit_complete=False,original_overdue_batches_closed=0,live_trading_approved=False,
        network_requests=len(json.loads((PUB/'http_manifest.json').read_text())),external_review='NOT_USED_USER_REQUEST',
        review_sha256=sha(REVIEW),output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'cases.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
