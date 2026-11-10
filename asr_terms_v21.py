"""Complete the three remaining date-only asr event contracts, without refitting."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_cash_v14 import connected_components, physical_orders
from asr_coverage_v18 import counts, identity
from asr_holding_tax_v20 import evaluate as cash_evaluate
from asr_primary_v19 import evaluate as primary_evaluate

SPEC = ROOT/'research/asr_v21_asr_terms.json'
REVIEW = ROOT/'research/asr_v21_reviewed_terms.json'
PUB = ROOT/'reports_v3/asr_v21'
REGISTRATION = '95dee79'
PASS_STATES = {'PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY','PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY'}


def checked_spec():
    if SPEC.read_bytes() != subprocess.check_output(['git','show',REGISTRATION+':research/asr_v21_asr_terms.json'],cwd=ROOT):
        raise ValueError('Changed preregistration')
    spec = json.loads(SPEC.read_text())
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def evaluate(case,orders,bars,calendar,catalog,item):
    event = item['event']
    if any(pd.to_numeric(event[k]) != 0 for k in ['bonus_per_share','transfer_per_share']):
        return primary_evaluate(case,orders,bars,calendar,catalog,item)
    return cash_evaluate(case,orders,bars,calendar,catalog,event)


def overlay(base,cases,targets):
    out = base.copy();positions = {identity(r):i for i,r in enumerate(out.to_dict('records'))}
    allowed = {identity(t) for t in targets};seen = set()
    if len(positions) != len(base) or len(allowed) != len(targets): raise ValueError('Duplicate coverage identity')
    for c in cases:
        key = identity(c)
        if key not in positions or key not in allowed or key in seen: raise ValueError('Missing/duplicate/unregistered target')
        seen.add(key);i = positions[key]
        if out.at[i,'state'] != 'PRIMARY_DATES_ONLY': raise ValueError('Not a registered date-only association')
        if c['status'] not in PASS_STATES|{'REJECTED'}: raise ValueError('Unknown settlement outcome')
        state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        h = dict(version=21,artifact='reports_v3/asr_v21/cases.json',case_id=c['case_id'],mode='cohort',
            state=state,original_status=c['status'],reason=c.get('reason',''))
        history = json.loads(out.at[i,'history_json']);history.append(h)
        out.at[i,'history_json'] = json.dumps(history,ensure_ascii=False,separators=(',',':'))
        out.at[i,'state'] = state;out.at[i,'current_refs_json'] = json.dumps([h['artifact']+'#'+h['case_id']])
        out.at[i,'current_reasons_json'] = json.dumps([c['reason']] if c['status'] == 'REJECTED' else [])
    if seen != allowed: raise ValueError('Incomplete registered coverage')
    return out


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());PUB.mkdir(exist_ok=True)
    events = {(e['symbol'],e['ex_date']):e for e in review['events']}
    expected = {(t['symbol'],t['ex_date']) for t in spec['targets']}
    if set(events) != expected or len(events) != len(review['events']): raise ValueError('Changed reviewed event scope')
    for item in events.values():
        if item['source'] not in spec['sources'] or sha(ROOT/item['source']['file']) != item['source']['sha256']:
            raise ValueError('Changed primary source')
        e = item['event']
        if (e['symbol'],e['ex_date'],e['primary_sha256'],e['announcement_date'],e['primary_verified']) != (
                item['symbol'],item['ex_date'],item['source']['sha256'],item['source']['published_date'],True):
            raise ValueError('Changed primary event identity')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());accounts = {};bars = {};cases = []
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    for account in sorted({t['account'] for t in spec['targets']}):
        frames = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+s+'.csv')) for s in ['batches','orders']]
        frames[1] = frames[1].assign(source_order_row=range(len(frames[1])));accounts[account] = frames
    for symbol in sorted({t['symbol'] for t in spec['targets']}):
        item = next(x for x in manifest['results'] if x['symbol'] == symbol)
        for source in [item['bars']]+item['receipts']:
            if sha(ROOT/'data_research/asr_v8'/source['file']) != source['sha256']:
                raise ValueError('Changed market input: '+source['file'])
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']);bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
    for i,t in enumerate(spec['targets']):
        account,symbol = t['account'],t['symbol'];batches,orders = accounts[account]
        case = dict(t,case_id='target_'+str(i),mode='cohort',initial_cash_cny=spec['capital_cny'],
            slippage_bps=next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account),complete_event_coverage=False,
            qualified_model_win_rate=None,real_brokerage_reconciliation=False,account_allocation_verified=False)
        try:
            target = batches[batches.batch_id.eq(t['batch_id'])].to_dict('records')
            if len(target) != 1 or any(target[0][k] != t[k] for k in ['symbol','entry_date','exit_date']): raise ValueError('Changed original target')
            component = next(g for g in connected_components(batches[batches.symbol.eq(symbol)],spec['evidence_cutoff']) if t['batch_id'] in [b['batch_id'] for b in g])
            case['batch_ids'] = [int(b['batch_id']) for b in component];converted = physical_orders(component,orders)
            if next(o['quantity'] for o in converted if o['side'] == 'buy' and o['batch_id'] == t['batch_id']) != t['original_quantity']:
                raise ValueError('Changed registered quantity')
            item = events[(symbol,t['ex_date'])]
            if item['event']['record_date'] != t['record_date']: raise ValueError('Changed registered record date')
            case = evaluate(case,converted,bars[symbol],calendar,catalog[catalog.symbol.eq(symbol)],item)
        except ValueError as exc: case.update(status='REJECTED',rejection_stage='order_conversion',reason=str(exc))
        cases.append(case)
    dump(PUB/'cases.json',cases)
    coverage = overlay(pd.read_csv(ROOT/'reports_v3/asr_v20/coverage.csv'),cases,spec['targets']);coverage.to_csv(PUB/'coverage.csv',index=False)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',preregistration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=len(cases),event_count=len(events),
        case_counts=dict(Counter(c['status'] for c in cases)),rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        target_counts_by_model={m:dict(Counter(c['status'] for c in cases if c['account'].split('__')[0] == m)) for m in sorted({c['account'].split('__')[0] for c in cases})},
        complete_component_batches=sum(len(c['batch_ids']) for c in cases),multi_batch_components=sum(len(c['batch_ids']) > 1 for c in cases),
        coverage=counts(coverage),coverage_by_model={m:counts(g) for m,g in coverage.groupby('model')},
        source_history_references=sum(len(json.loads(h)) for h in coverage.history_json),
        qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,strict_pit_complete=False,original_overdue_batches_closed=0,live_trading_approved=False,
        network_requests=0,external_review='NOT_USED_USER_REQUEST',review_sha256=sha(REVIEW),
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'cases.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
