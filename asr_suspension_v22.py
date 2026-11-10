"""Frozen-order diagnostics with non-executable suspension reference marks."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_collect_suspension_v22 import checked_spec, PUB
from asr_cash_v14 import eligible_events
from asr_coverage_v18 import identity, counts as old_counts
from asr_share_expansion_v17 import transfer_plan
from cash_settlement import number, money
from holding_tax_v20 import HoldingCashLedger, validate_event
from legacy_cash_v15 import LegacyCashLedger, legacy_fees

REVIEW = ROOT/'research/asr_v22_reviewed_suspension.json'
SCHEMA = ROOT/'research/asr_v22_reference_schema.json'
PASS = 'PASS_REFERENCE_MARK_SETTLEMENT_SCENARIO_ONLY'
REFERENCE_STATE = 'LOCAL_REFERENCE_SCENARIO_PASS'


def checked_evidence():
    spec = checked_spec()
    original = subprocess.check_output(['git','show','38e36f8:research/asr_v22_reference_schema.json'],cwd=ROOT)
    if SCHEMA.read_bytes() != original: raise ValueError('Changed reference output contract')
    schema = json.loads(original)
    for p,h in schema['evidence_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed suspension evidence: '+p)
    return spec,json.loads(REVIEW.read_text())


def check_execution(orders,frame,status,interval,sessions):
    """References never enter execution validation or change original raw OHLC."""
    if not frame.index.is_unique: raise ValueError('Duplicate raw dates')
    days = set(sessions.strftime('%Y-%m-%d'))
    for o in orders:
        d = o['date']
        if d not in days or o['side'] not in ['buy','sell']: raise ValueError('Invalid order clock/side')
        if interval['start_date'] <= d < interval['resume_date'] or status.get(d,{}).get('tradestatus') != '1':
            raise ValueError('Non-trading original order: '+d)
        if pd.Timestamp(d) not in frame.index: raise ValueError('Missing original executable bar: '+d)
        b = frame.loc[pd.Timestamp(d)]
        if b.source_row_valid != True or b.is_suspended != False or b.is_st != False:
            raise ValueError('Invalid original executable status: '+d)
        if number(b.raw_open) <= 0 or number(b.raw_open) != number(o['original_raw_price']):
            raise ValueError('Original executable raw open differs')
        if number(o['quantity']) <= 0 or number(o['quantity']) != int(number(o['quantity'])):
            raise ValueError('Invalid original physical quantity')


def reference_schedule(frame,sessions,event,interval,status,registered_missing):
    """Sequential only: a future resumption close cannot affect an earlier mark."""
    if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
        raise ValueError('Invalid raw price dates')
    if any(pd.Timestamp(event[k]) not in sessions for k in ['record_date','ex_date']):
        raise ValueError('Missing entitlement session')
    previous = anchor = anchor_price = None;adjustments = [];rows = [];missing = []
    for day in sessions:
        d = str(day.date());flag = status.get(d,{}).get('tradestatus')
        suspended = interval['start_date'] <= d < interval['resume_date']
        if day in frame.index:
            b = frame.loc[day]
            if suspended or flag != '1' or b.source_row_valid != True or b.is_suspended != False or number(b.raw_close) <= 0:
                raise ValueError('Conflicting/invalid observed mark: '+d)
            previous = number(b.raw_close);anchor = d;anchor_price = previous;adjustments = []
            observed = str(previous)
        else:
            if not suspended or flag != '0' or d not in registered_missing:
                raise ValueError('Unevidenced missing raw mark: '+d)
            if previous is None: raise ValueError('No earlier observed raw anchor')
            missing.append(d);observed = None
            if d == event['ex_date']:
                if event['announcement_date'] > d: raise ValueError('Future action terms')
                previous = (previous-number(event['cash_per_share']))/(1+number(event['bonus_per_share'])+number(event['transfer_per_share']))
                if previous <= 0: raise ValueError('Nonpositive theoretical reference')
                adjustments.append(event['event_id'])
        rows.append(dict(date=d,observed_raw_close=observed,reference_price=str(previous),
            is_theoretical=observed is None,reference_not_executable=True,fair_value_certified=False,
            official_historical_reference_verified=False,anchor_date=anchor,anchor_raw_close=str(anchor_price),
            applied_event_ids=list(adjustments),hypothetical_cent_tick_price=str(money(previous)),
            hypothetical_tick_minus_reference=str(money(previous)-previous)))
    if missing != list(registered_missing): raise ValueError('Changed registered missing-date scope')
    return rows


def reference_snapshot(ledger,mark,symbol):
    held = ledger.quantities(ledger.physical_lots).get(symbol,0)
    value = ledger.snapshot({symbol:mark['reference_price']} if held else {})
    value['reference_stock_value_cny'] = value['stock_value'];value['reference_nav_cny'] = value['nav_cny']
    theoretical = bool(held and mark['is_theoretical'])
    if theoretical: value['stock_value'] = value['nav_cny'] = None
    value.update(theoretical_held_mark=theoretical,reference_mark=mark,
        reference_mark_enables_execution=False,reference_mark_in_available_cash=False,
        fair_value_certified=False,real_brokerage_reconciliation=False)
    return value


def replay(orders,frame,sessions,event,capital,slip,marks):
    transfer = number(event['transfer_per_share']) != 0 or number(event['bonus_per_share']) != 0
    if transfer:
        actual,added = transfer_plan(orders,event)
        component = {k:event[k] for k in ['symbol','announcement_date','record_date','ex_date','pay_date','cash_per_share',
            'announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict','primary_verified','primary_sha256']}
        component.update(event_id='v17_cash_component_'+event['symbol'],bonus_per_share='0',transfer_per_share='0')
        ledger = LegacyCashLedger(capital,sessions,[component])
    else:
        validate_event(event)
        actual = deepcopy(orders);added = 0;ledger = HoldingCashLedger(capital,sessions,[event])
    snapshots = [];symbol = event['symbol'];credited = False
    for day,mark in zip(sessions,marks):
        ledger.on_open(day)
        for o in actual:
            if o['date'] != str(day.date()): continue
            # Execution only reads the original frame, never the reference trace.
            p = number(frame.loc[day,'raw_open'])*(1+(1 if o['side'] == 'buy' else -1)*number(slip)/10000)
            getattr(ledger,o['side'])(symbol,o['quantity'],p,legacy_fees(day,symbol,o['quantity'],p,o['side']))
        ledger.on_close()
        if transfer and str(day.date()) == event['credit_date']:
            if ledger.quantities(ledger.physical_lots).get(symbol) != orders[0]['quantity'] or len(ledger.claims) != 1:
                raise ValueError('Original entitlement position differs')
            ledger.physical_lots.append(dict(symbol=symbol,acquired=day,quantity=added))
            ledger.tax_lots.append(dict(id=len(ledger.tax_lots),symbol=symbol,acquired=day,quantity=added))
            ledger._record('announced_transfer_close',symbol=symbol,quantity=added,
                allocation_is_scenario=True,new_share_tax_age_certified=False,account_receipt_verified=False)
            credited = True
        snapshots.append(reference_snapshot(ledger,mark,symbol))
    if any(ledger.quantities(ledger.physical_lots).values()) or (transfer and not credited):
        raise ValueError('Unclosed reference-mark component')
    if any(r['kind'] == 'tax_debit' for r in ledger.receipts): raise AssertionError('Invented tax debit')
    return dict(status=PASS,ledger_kind='legacy_transfer' if transfer else 'natural_period_cash',
        execution_orders=actual,transferred_quantity=added,original_entitled_quantity=orders[0]['quantity'],
        snapshots=snapshots,receipts=ledger.receipts,final_snapshot=snapshots[-1],
        conditional_economic_pnl_cny=str(money(number(snapshots[-1]['nav_cny'])-capital)),
        tax_disposals=getattr(ledger,'tax_disposals',[]),new_share_tax_age_certified=False,
        new_share_tax_age_used_for_dividend=False,account_allocation_verified=False)


def evaluate(case,bars,calendar,catalog,event,interval,status,missing):
    out = dict(case,events=[event]);stage = 'known_entitlements'
    try:
        orders = out['orders']
        if eligible_events(orders,catalog,{(event['symbol'],event['ex_date']):event}) != [event]:
            raise ValueError('Extra/missing target entitlement')
        sessions = pd.DatetimeIndex(pd.to_datetime(out['sessions']))
        if list(sessions) != list(calendar[(calendar >= sessions[0])&(calendar <= sessions[-1])]):
            raise ValueError('Incomplete original sessions')
        frame = bars.set_index('date');stage = 'raw_execution'
        check_execution(orders,frame,status,interval,sessions)
        stage = 'reference_evidence'
        out['reference_schedule'] = reference_schedule(frame,sessions,event,interval,status,missing)
        stage = 'action_scope'
        if event['symbol'] == 'sh601599':
            raise ValueError('MODERN_TRANSFER_CREDIT_AND_NEW_SHARE_TAX_UNVERIFIED')
        stage = 'ledger_replay'
        out.update(replay(orders,frame,sessions,event,out['initial_cash_cny'],out['slippage_bps'],out['reference_schedule']))
    except ValueError as exc: out.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
    return out


def counts(frame):
    value = old_counts(frame)
    value['state_counts'][REFERENCE_STATE] = int(frame.state.eq(REFERENCE_STATE).sum())
    value['reference_passed_events'] = len(frame[frame.state.eq(REFERENCE_STATE)][['symbol','ex_date']].drop_duplicates())
    if sum(value['state_counts'].values()) != len(frame): raise ValueError('Unknown coverage state')
    return value


def overlay(base,cases,targets):
    out = base.copy();positions = {identity(r):i for i,r in enumerate(out.to_dict('records'))}
    allowed = {identity(t) for t in targets};seen = set()
    if len(positions) != len(base) or len(allowed) != len(targets): raise ValueError('Duplicate coverage identity')
    for c in cases:
        k = identity(c)
        if k not in allowed or k not in positions or k in seen: raise ValueError('Missing/duplicate/unregistered target')
        seen.add(k);i = positions[k]
        if out.at[i,'state'] != 'EXPLICIT_REJECTION': raise ValueError('Not an original gap rejection')
        if c['status'] not in [PASS,'REJECTED']: raise ValueError('Unknown settlement outcome')
        state = REFERENCE_STATE if c['status'] == PASS else 'EXPLICIT_REJECTION'
        h = dict(version=22,artifact='reports_v3/asr_v22/cases.json',case_id=c['case_id'],mode='cohort',
            state=state,original_status=c['status'],reason=c.get('reason',''))
        history = json.loads(out.at[i,'history_json']);history.append(h)
        out.at[i,'history_json'] = json.dumps(history,ensure_ascii=False,separators=(',',':'))
        out.at[i,'state'] = state;out.at[i,'current_refs_json'] = json.dumps([h['artifact']+'#'+h['case_id']])
        out.at[i,'current_reasons_json'] = json.dumps([c['reason']] if c['status'] == 'REJECTED' else [])
    if seen != allowed: raise ValueError('Incomplete registered coverage')
    return out


def run():
    spec,review = checked_evidence();PUB.mkdir(exist_ok=True)
    old = json.loads((ROOT/'reports_v3/asr_v21/cases.json').read_text())
    events = {(x['symbol'],x['ex_date']):x['event'] for x in json.loads((ROOT/'research/asr_v21_reviewed_terms.json').read_text())['events']}
    intervals = {x['symbol']:x for x in review['intervals']}
    if len(intervals) != len(review['intervals']) or set(intervals) != set(spec['missing_holding_dates']):
        raise ValueError('Changed suspension interval scope')
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());bars = {};flags = {};cases = []
    for symbol in intervals:
        item = next(x for x in manifest['results'] if x['symbol'] == symbol)
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']);bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
        receipt = next(x for x in item['receipts'] if x['file'].endswith('/status.json.gz'))
        status = json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()))
        if status['error_code'] != '0' or status['symbol'] != symbol: raise ValueError('Wrong provider status source')
        rows = [dict(zip(status['fields'],r)) for r in status['rows']];flags[symbol] = {r['date']:r for r in rows}
        if len(flags[symbol]) != len(rows): raise ValueError('Duplicate provider status')
        interval = intervals[symbol]
        expected = calendar[(calendar >= pd.Timestamp(interval['start_date']))&(calendar < pd.Timestamp(interval['resume_date']))].strftime('%Y-%m-%d').tolist()
        if expected != spec['missing_holding_dates'][symbol] or len(expected) != interval['missing_session_count']:
            raise ValueError('Changed suspension/calendar scope')
    if len(old) != len(spec['targets']): raise ValueError('Changed target count')
    for t,prior in zip(spec['targets'],old):
        if any(prior[k] != v for k,v in t.items()) or prior['status'] != 'REJECTED' or prior['rejection_stage'] != 'raw_bars':
            raise ValueError('Changed frozen case identity')
        case = deepcopy(prior)
        case['prior_v21_refusal'] = {k:case.pop(k) for k in ['status','rejection_stage','reason']}
        case.update(real_brokerage_reconciliation=False,qualified_model_win_rate=None,account_allocation_verified=False)
        symbol = t['symbol']
        cases.append(evaluate(case,bars[symbol],calendar,catalog[catalog.symbol.eq(symbol)],events[(symbol,t['ex_date'])],
            intervals[symbol],flags[symbol],spec['missing_holding_dates'][symbol]))
    dump(PUB/'cases.json',cases)
    coverage = overlay(pd.read_csv(ROOT/'reports_v3/asr_v21/coverage.csv'),cases,spec['targets']);coverage.to_csv(PUB/'coverage.csv',index=False)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',generated_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='755368a',reference_output_contract_commit='38e36f8',target_count=len(cases),event_count=len(events),
        case_counts=dict(Counter(c['status'] for c in cases)),rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        coverage=counts(coverage),coverage_by_model={m:counts(g) for m,g in coverage.groupby('model')},
        source_history_references=sum(len(json.loads(h)) for h in coverage.history_json),
        unique_reference_gap_dates=len({(c['symbol'],r['date']) for c in cases for r in c.get('reference_schedule',[]) if r['is_theoretical']}),
        missing_observed_nav_snapshots=sum(s['nav_cny'] is None for c in cases for s in c.get('snapshots',[])),
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,strict_pit_complete=False,original_overdue_batches_closed=0,live_trading_approved=False,
        network_requests=len(json.loads((PUB/'http_manifest.json').read_text())),external_review='NOT_USED_USER_REQUEST',
        review_sha256=sha(REVIEW),output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'cases.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
