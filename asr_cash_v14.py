"""Preregistered fixed-exposure cash accounting; never a model backtest."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from cash_settlement import number, validate_cash_event
from settlement_bridge_v9 import replay_event_orders, require_model_qualification

SPEC = ROOT/'research/asr_v14_cash_settlement.json'
PUB = ROOT/'reports_v3/asr_v14'
DATA = ROOT/'data_research/asr_v14'
REGISTRATION = '8e7a0f368938222577a9a969f80ddc63b1238b6b'


def checked_spec():
    original = subprocess.check_output(['git','show',REGISTRATION+':research/asr_v14_cash_settlement.json'],cwd=ROOT)
    if SPEC.read_bytes() != original: raise ValueError('Changed preregistration')
    spec = json.loads(original)
    for group in ['inputs_sha256','frozen_sha256']:
        for file,digest in spec[group].items():
            if sha(ROOT/file) != digest: raise ValueError('Changed input: '+file)
    return spec


def cash_events(review, keys):
    events = {}
    for term in review['terms']:
        key = (term['symbol'],term['ex_date'])
        if key not in keys: continue
        if (not term['primary_terms_reviewed'] or term['tax_conflict'] or term['share_class'] != 'A'
                or term['tax_policy'] != 'post2015_personal_unrestricted_deferred_tax'):
            raise ValueError('Unsupported cash terms')
        source = term['source']
        if sha(ROOT/source['file']) != source['sha256']: raise ValueError('Changed primary PDF')
        e = {k:term[k] for k in ['symbol','record_date','ex_date','pay_date','cash_per_share',
                                 'bonus_per_share','transfer_per_share']}
        e.update(event_id='v14_'+term['symbol']+'_'+term['ex_date'],announcement_date=source['published_date'],
                 primary_verified=True,primary_sha256=source['sha256'])
        events[key] = validate_cash_event(e)
    if set(events) != set(keys): raise ValueError('Missing cash terms')
    return events


def connected_components(batches, cutoff):
    """Inclusive intervals: an exit and re-entry on the same day stay connected."""
    groups = [];end = ''
    for row in batches.sort_values(['entry_date','batch_id']).to_dict('records'):
        if not groups or row['entry_date'] > end:
            groups.append([]);end = ''
        groups[-1].append(row)
        end = max(end, row['exit_date'] if pd.notna(row['exit_date']) else cutoff)
    return groups


def physical_orders(batches, orders):
    """Translate unique fully filled batch exits; preserve original CSV row order."""
    converted = []
    for b in batches:
        if not b['closed'] or pd.isna(b['exit_date']): raise ValueError('Open component/batch')
        original = orders[orders.batch_id == b['batch_id']]
        filled = original[original.filled_qty.map(number) > 0]
        if len(filled) != 2 or set(filled.side) != {'buy','sell'}:
            raise ValueError('Ambiguous/partial batch fills')
        buy = filled[filled.side == 'buy'].iloc[0];sell = filled[filled.side == 'sell'].iloc[0]
        if any(r.status != 'filled' or number(r.requested_qty) != number(r.filled_qty) for r in filled.itertuples()):
            raise ValueError('Ambiguous/partial batch fills')
        quantity = number(buy.filled_qty)
        if quantity <= 0 or quantity != int(quantity) or quantity % 100:
            raise ValueError('Original BUY not integer round lot')
        if (buy.date != b['entry_date'] or sell.date != b['exit_date'] or buy.date >= sell.date
                or buy.symbol != b['symbol'] or sell.symbol != b['symbol'] or number(sell.filled_qty) <= 0):
            raise ValueError('Original batch/date/symbol mismatch')
        for r in [buy,sell]:
            converted.append(dict(date=r.date,symbol=r.symbol,side=r.side,quantity=int(quantity),
                batch_id=int(b['batch_id']),source_order_row=int(r.source_order_row),
                original_filled_qty=str(r.filled_qty),original_requested_qty=str(r.requested_qty),
                original_raw_price=str(r.raw_price),original_execution_price=str(r.execution_price),
                original_notional=str(r.notional),original_commission=str(r.commission),
                original_transfer_fee=str(r.transfer_fee),original_stamp_tax=str(r.stamp_tax)))
    return sorted(converted,key=lambda r:r['source_order_row'])


def eligible_events(orders, catalog, events):
    """Enumerate every known entitlement in the replay; catalog remains a lower bound."""
    held = 0;end_positions = {}
    for day,group in pd.DataFrame(orders).groupby('date',sort=True):
        held += sum(r.quantity*(1 if r.side == 'buy' else -1) for r in group.itertuples())
        if held < 0: raise ValueError('Negative physical position')
        end_positions[day] = held
    days = sorted(end_positions)
    selected = []
    for row in catalog.to_dict('records'):
        record = row['record_date']
        if pd.notna(record):
            prior = [d for d in days if d <= record]
        else:
            prior = [d for d in days if d < row['ex_date']]
        if not prior or end_positions[prior[-1]] <= 0: continue
        key = (row['symbol'],row['ex_date'])
        if key not in events: raise ValueError('Additional unknown/unsupported entitlement: '+'@'.join(key))
        selected.append(events[key])
    return sorted(selected,key=lambda e:e['ex_date'])


def check_bars(orders, bars, sessions):
    frame = bars.set_index('date')
    if not frame.index.is_unique: raise ValueError('Duplicate raw dates')
    held = 0
    grouped = {d:g for d,g in pd.DataFrame(orders).groupby('date',sort=False)}
    for day in sessions:
        key = str(day.date())
        for r in grouped.get(key,pd.DataFrame()).itertuples():
            if day not in frame.index: raise ValueError('Missing exact raw order bar: '+key)
            bar = frame.loc[day]
            if (any(pd.isna(bar[k]) for k in ['source_row_valid','is_suspended','is_st']) or
                    bar.source_row_valid != True or bar.is_suspended != False or bar.is_st != False):
                raise ValueError('Invalid/suspended/ST/unknown trade status: '+key)
            if number(bar.raw_open) <= 0: raise ValueError('Invalid raw open: '+key)
            if number(r.original_raw_price) != number(bar.raw_open): raise ValueError('Original raw open differs')
            held += r.quantity*(1 if r.side == 'buy' else -1)
        if held:
            if day not in frame.index: raise ValueError('Missing exact holding mark: '+key)
            bar = frame.loc[day]
            if pd.isna(bar.source_row_valid) or bar.source_row_valid != True or number(bar.raw_close) <= 0:
                raise ValueError('Invalid exact holding mark: '+key)


def run_case(case, batches, orders, bars, calendar, catalog, events, spec, slip):
    result = dict(case,slippage_bps=slip,initial_cash_cny=spec['capital_cny'],
        complete_event_coverage=False,qualified_model_win_rate=None,real_brokerage_reconciliation=False)
    stage = 'order_conversion'
    try:
        translated = physical_orders(batches,orders);result['orders'] = translated
        stage = 'known_entitlements'
        selected = eligible_events(translated,catalog,events);result['events'] = selected
        if not set(case['target_events']).issubset({e['event_id'] for e in selected}):
            raise ValueError('Target entitlement missing')
        end = max([r['date'] for r in translated]+[e['pay_date'] for e in selected])
        start = min(r['date'] for r in translated)
        after = calendar[calendar >= pd.Timestamp(end)]
        if after.empty: raise ValueError('Payment outside frozen calendar')
        sessions = calendar[(calendar >= pd.Timestamp(start)) & (calendar <= after[0])]
        result['sessions'] = [str(d.date()) for d in sessions]
        stage = 'raw_bars';check_bars(translated,bars,sessions)
        stage = 'ledger_replay'
        value = replay_event_orders(translated,{case['symbol']:bars},sessions,selected,
                                   initial_cash=spec['capital_cny'],slippage_bps=slip)
        result.update(value)
    except ValueError as exc:
        result.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
    return result


def run():
    spec = checked_spec();PUB.mkdir(exist_ok=True);DATA.mkdir(exist_ok=True)
    review = json.loads((ROOT/'research/asr_v13_reviewed_actions.json').read_text())
    keys = {(t['symbol'],t['ex_date']) for t in spec['targets']}
    events = cash_events(review,keys)
    rules = json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())
    for r in rules['rules']:
        if sha(ROOT/r['file']) != r['sha256']: raise ValueError('Changed rule evidence')
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    source = {};bars = {}
    for symbol in sorted({s for s,_ in keys}):
        item = next(r for r in manifest['results'] if r['symbol'] == symbol)
        for entry in [item['bars']]+item['receipts']:
            path = ROOT/'data_research/asr_v8'/entry['file']
            if sha(path) != entry['sha256']: raise ValueError('Changed frozen raw data')
            source[str(path.relative_to(ROOT))] = entry['sha256']
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file'])
        bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    accounts = {};results = [];cohort_index = []
    for account in sorted({t['account'] for t in spec['targets']}):
        frames = []
        for suffix in ['batches','orders']:
            name = account+'__'+suffix+'.csv';path = ROOT/'data_research/asr_v11'/name
            if sha(path) != v11['all_output_sha256'][name]: raise ValueError('Changed frozen account')
            source[str(path.relative_to(ROOT))] = sha(path)
            frames.append(pd.read_csv(path))
        accounts[account] = frames
    for i,t in enumerate(spec['targets']):
        batches,orders = accounts[t['account']]
        orders = orders.assign(source_order_row=range(len(orders)))
        subset = batches[batches.batch_id == t['batch_id']].to_dict('records')
        if len(subset) != 1 or any(subset[0][k] != t[k] for k in ['symbol','entry_date','exit_date']):
            raise ValueError('Frozen target batch mismatch')
        case = dict(case_id=f'isolated_{i:02d}',mode='isolated',account=t['account'],symbol=t['symbol'],
                    batch_ids=[t['batch_id']],target_indices=[i],target_events=[events[(t['symbol'],t['ex_date'])]['event_id']])
        slip = next(r['slippage_bps'] for r in v11['runs'] if r['id'] == t['account'])
        results.append(run_case(case,subset,orders,bars[t['symbol']],calendar,
                               catalog[catalog.symbol == t['symbol']],events,spec,slip))
    for (account,symbol),targets in pd.DataFrame(spec['targets']).assign(target_index=range(len(spec['targets']))).groupby(['account','symbol']):
        batches,orders = accounts[account];orders = orders.assign(source_order_row=range(len(orders)))
        for component in connected_components(batches[batches.symbol == symbol],spec['evidence_cutoff']):
            ids = [int(b['batch_id']) for b in component];members = targets[targets.batch_id.isin(ids)]
            if members.empty: continue
            case = dict(case_id=f'cohort_{len(cohort_index):02d}',mode='cohort',account=account,symbol=symbol,
                batch_ids=ids,target_indices=members.target_index.tolist(),
                target_events=sorted({events[(symbol,t.ex_date)]['event_id'] for t in members.itertuples()}))
            cohort_index.append(case)
            slip = next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
            results.append(run_case(case,component,orders,bars[symbol],calendar,catalog[catalog.symbol == symbol],events,spec,slip))
    for directory in [DATA,PUB]:
        dump(directory/'cases.json',results);dump(directory/'cohort_index.json',cohort_index)
    qualification = dict(complete_event_coverage=False,strict_pit=False,exit_risk_coverage=False,
                         all_action_types_supported=False,historical_fees_verified=False)
    try: require_model_qualification(qualification)
    except ValueError as exc: block = str(exc)
    else: raise AssertionError('Incomplete evidence promoted')
    counts = {mode:dict(Counter(r['status'] for r in results if r['mode'] == mode)) for mode in ['isolated','cohort']}
    summary = dict(name='asr',phase=spec['phase'],generated_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit=REGISTRATION,spec_sha256=sha(SPEC),status='PAPER_ONLY_BLOCKED',
        target_count=len(spec['targets']),event_count=len(events),case_counts=counts,
        cohort_count=len(cohort_index),cohort_batch_count=sum(len(c['batch_ids']) for c in cohort_index),
        rejection_reasons=dict(Counter(r['reason'] for r in results if r['status'] == 'REJECTED')),
        source_sha256=source,output_sha256={str(p.relative_to(ROOT)):sha(p) for directory in [DATA,PUB]
                                          for p in [directory/'cases.json',directory/'cohort_index.json']},
        no_target_selection_by_pnl=True,new_market_backtest=False,model_retrained=False,
        qualified_win_rate=None,win_rate_improvement_proven=False,live_trading_approved=False,
        complete_event_coverage=False,original_overdue_batches_closed=0,full_model_block_reason=block,
        scope='Isolated and connected-symbol fixed-order diagnostics; not full custody or strategy returns',
        fees='Verified transfer schedule; commission/stamp/rounding are scenarios; no broker tax debit',
        jev_review='UNAVAILABLE_NO_MCP_TOOL')
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2))
    return summary


if __name__ == '__main__': run()
