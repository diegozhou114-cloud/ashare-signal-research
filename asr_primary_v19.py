"""Replay all remaining previously reviewed events against complete v11 components."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_cash_v14 import physical_orders, connected_components, eligible_events, check_bars, validate_cash_event
from asr_legacy_v15 import replay as replay_legacy
from asr_share_expansion_v17 import replay_transfer
from legacy_cash_v15 import validate_legacy_event, number
from settlement_bridge_v9 import replay_event_orders
from asr_coverage_v18 import counts, identity

SPEC = ROOT/'research/asr_v19_primary_settlement.json'
REVIEW = ROOT/'research/asr_v19_reviewed_primary.json'
PUB = ROOT/'reports_v3/asr_v19'
REGISTRATION = '4c6b8b6'


def checked_spec():
    if SPEC.read_bytes() != subprocess.check_output(['git','show',REGISTRATION+':research/asr_v19_primary_settlement.json'],cwd=ROOT):
        raise ValueError('Changed preregistration')
    spec = json.loads(SPEC.read_text())
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def prepare_event(item,orders):
    e = deepcopy(item['event'])
    if number(e['bonus_per_share']): raise ValueError('BONUS_TAX_BASIS_ALLOCATION_UNSUPPORTED')
    if number(e['transfer_per_share']):
        held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in orders if o['date'] <= e['record_date'])
        additional = number(held)*number(e['transfer_per_share'])
        if additional != int(additional): raise ValueError('FRACTIONAL_ALLOCATION_UNVERIFIED')
        if len(orders) != 2: raise ValueError('MULTI_BATCH_TRANSFER_UNSUPPORTED')
        return e,'transfer'
    if item['regime'] == 'legacy':
        if e['symbol'].startswith('sh'): raise ValueError('SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED')
        return validate_legacy_event(e),'legacy_cash'
    if item['regime'] != 'modern': raise ValueError('Unknown primary tax regime')
    return validate_cash_event(e),'modern_cash'


def evaluate(case,orders,bars,calendar,catalog,item):
    out = dict(case,orders=orders);stage = 'primary_terms'
    try:
        e,kind = prepare_event(item,orders);out.update(event_kind=kind,events=[e])
        stage = 'known_entitlements'
        selected = eligible_events(orders,catalog,{(e['symbol'],e['ex_date']):e})
        if selected != [e]: raise ValueError('Target entitlement missing')
        end = max([o['date'] for o in orders]+[e['pay_date']]);start = min(o['date'] for o in orders)
        after = calendar[calendar >= pd.Timestamp(end)]
        if after.empty: raise ValueError('Missing payment calendar')
        sessions = calendar[(calendar >= pd.Timestamp(start)) & (calendar <= after[0])]
        out['sessions'] = [str(d.date()) for d in sessions]
        stage = 'raw_bars';check_bars(orders,bars,sessions)
        stage = 'ledger_replay'
        if kind == 'modern_cash':
            result = replay_event_orders(orders,{e['symbol']:bars},sessions,[e],initial_cash=case['initial_cash_cny'],slippage_bps=case['slippage_bps'])
        elif kind == 'legacy_cash':
            result = replay_legacy(orders,bars,sessions,[e],case['initial_cash_cny'],case['slippage_bps'])
        else:
            result = replay_transfer(orders,bars,sessions,e,case['initial_cash_cny'],case['slippage_bps'])
        if any(number(q) for q in result['final_snapshot']['physical_shares'].values()): raise ValueError('Component not flat at end')
        out.update(result)
    except ValueError as exc: out.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
    return out


def overlay(base,cases):
    out = base.copy();positions = {identity(r):i for i,r in enumerate(out.to_dict('records'))};seen = set()
    for c in cases:
        key = identity(c)
        if key not in positions or key in seen: raise ValueError('Missing/duplicate coverage target')
        seen.add(key);i = positions[key]
        if out.at[i,'state'] != 'PRIMARY_ACTION_NOT_REPLAYED_V11': raise ValueError('Overlay exceeds registered pending population')
        state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        if c['status'] not in ['REJECTED','PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST','PASS_LEGACY_CASH_SCENARIO_ONLY','PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY']:
            raise ValueError('Unknown settlement outcome')
        item = dict(version=19,artifact='reports_v3/asr_v19/cases.json',case_id=c['case_id'],mode='cohort',
                    state=state,original_status=c['status'],reason=c.get('reason',''))
        history = json.loads(out.at[i,'history_json']);history.append(item)
        out.at[i,'history_json'] = json.dumps(history,ensure_ascii=False,separators=(',',':'))
        out.at[i,'current_refs_json'] = json.dumps([item['artifact']+'#'+item['case_id']])
        out.at[i,'current_reasons_json'] = json.dumps([c['reason']] if c['status'] == 'REJECTED' else [])
        out.at[i,'state'] = state
    return out


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());PUB.mkdir(exist_ok=True)
    reviewed = {(e['symbol'],e['ex_date']):e for e in review['events']}
    for item in review['events']:
        if sha(ROOT/item['source']['file']) != item['source']['sha256']: raise ValueError('Changed primary bytes')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');accounts = {};raw = {};cases = []
    for account in sorted({t['account'] for t in spec['targets']}):
        frames = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+suffix+'.csv')) for suffix in ['batches','orders']]
        frames[1] = frames[1].assign(source_order_row=range(len(frames[1])));accounts[account] = frames
    for symbol in sorted({t['symbol'] for t in spec['targets']}):
        item = next(x for x in manifest['results'] if x['symbol'] == symbol)
        raw[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']);raw[symbol]['date'] = pd.to_datetime(raw[symbol].date)
    for i,t in enumerate(spec['targets']):
        account,symbol = t['account'],t['symbol'];batches,orders = accounts[account]
        case = dict(t,case_id='target_'+str(i),mode='cohort',initial_cash_cny=spec['capital_cny'],
            slippage_bps=next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account),
            complete_event_coverage=False,qualified_model_win_rate=None,real_brokerage_reconciliation=False,account_allocation_verified=False)
        try:
            target = batches[batches.batch_id.eq(t['batch_id'])].to_dict('records')
            if len(target) != 1 or any(target[0][k] != t[k] for k in ['symbol','entry_date','exit_date']): raise ValueError('Frozen target mismatch')
            component = next(g for g in connected_components(batches[batches.symbol.eq(symbol)],spec['evidence_cutoff']) if t['batch_id'] in [b['batch_id'] for b in g])
            case['batch_ids'] = [int(b['batch_id']) for b in component]
            converted = physical_orders(component,orders)
            original_buy = next(o for o in converted if o['batch_id'] == t['batch_id'] and o['side'] == 'buy')
            if original_buy['quantity'] != t['original_quantity']: raise ValueError('Changed registered target quantity')
            case = evaluate(case,converted,raw[symbol],calendar,catalog[catalog.symbol.eq(symbol)],reviewed[(symbol,t['ex_date'])])
        except ValueError as exc: case.update(status='REJECTED',rejection_stage='order_conversion',reason=str(exc))
        cases.append(case)
    dump(PUB/'cases.json',cases)
    base = pd.read_csv(ROOT/'reports_v3/asr_v18/coverage.csv');coverage = overlay(base,cases);coverage.to_csv(PUB/'coverage.csv',index=False)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',preregistration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=len(cases),event_count=len(reviewed),
        case_counts=dict(Counter(c['status'] for c in cases)),rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        target_counts_by_model={m:dict(Counter(c['status'] for c in cases if c['account'].split('__')[0] == m)) for m in sorted({c['account'].split('__')[0] for c in cases})},
        complete_component_batches=sum(len(c['batch_ids']) for c in cases),multi_batch_components=sum(len(c['batch_ids']) > 1 for c in cases),
        coverage=counts(coverage),coverage_by_model={m:counts(g) for m,g in coverage.groupby('model',sort=True)},
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,original_overdue_batches_closed=0,live_trading_approved=False,network_requests=0,external_review='NOT_USED_USER_REQUEST',
        review_sha256=sha(REVIEW),output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'cases.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
