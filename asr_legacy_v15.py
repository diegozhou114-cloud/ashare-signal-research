"""Registered legacy cash cases and explicit share/rights scope gates."""
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal,ROUND_FLOOR,ROUND_CEILING
import json
import subprocess

import pandas as pd

from asr_collect_legacy_v15 import ROOT,SPEC,DATA,PUB
from asr_reference_ingest import dump,sha
from asr_cash_v14 import physical_orders,connected_components,eligible_events,check_bars
from cash_settlement import number,money
from legacy_cash_v15 import LegacyCashLedger,validate_legacy_event,legacy_fees

REGISTRATION = '07b07d9'
REVIEW = ROOT/'research/asr_v15_reviewed_legacy.json'


def checked_spec():
    original = subprocess.check_output(['git','show',REGISTRATION+':research/asr_v15_legacy_distribution.json'],cwd=ROOT)
    if SPEC.read_bytes() != original: raise ValueError('Changed v15 preregistration')
    spec = json.loads(original)
    for key in ['inputs_sha256','frozen_sha256']:
        for p,digest in spec[key].items():
            if sha(ROOT/p) != digest: raise ValueError('Changed frozen input: '+p)
    return spec


def allocation_bounds(quantity,ratio):
    q,r = number(quantity),number(ratio)
    if q <= 0 or q != int(q) or r < 0: raise ValueError('Requires integer original shares and nonnegative ratio')
    exact = q*r;low = int(exact.to_integral_value(rounding=ROUND_FLOOR));high = int(exact.to_integral_value(rounding=ROUND_CEILING))
    return dict(theoretical_quantity=str(exact),lower_quantity=low,upper_quantity=high,
                arithmetic_integer=low == high,account_allocation_verified=False)


def legacy_event(t):
    e = {k:t[k] for k in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share',
                         'announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict']}
    e.update(event_id='v15_'+t['symbol']+'_'+t['ex_date'],announcement_date=t['source']['published_date'],
             primary_sha256=t['source']['sha256'],primary_verified=t['primary_terms_reviewed'])
    return validate_legacy_event(e)


def replay(orders,bars,sessions,events,capital,slip):
    ledger = LegacyCashLedger(capital,sessions,events);frame = bars.set_index('date')
    grouped = {d:g for d,g in pd.DataFrame(orders).groupby('date',sort=False)};snapshots = []
    for day in sessions:
        ledger.on_open(day)
        for o in grouped.get(str(day.date()),pd.DataFrame()).itertuples():
            raw = number(frame.loc[day,'raw_open']);q = o.quantity
            price = raw*(1+(1 if o.side == 'buy' else -1)*number(slip)/10000)
            getattr(ledger,o.side)(o.symbol,q,price,legacy_fees(day,o.symbol,q,price,o.side))
        ledger.on_close()
        marks = {s:frame.loc[day,'raw_close'] for s,q in ledger.quantities(ledger.physical_lots).items() if q}
        snapshots.append(ledger.snapshot(marks))
    if any(r['kind'] == 'tax_debit' for r in ledger.receipts): raise AssertionError('Invented broker tax debit')
    return dict(status='PASS_LEGACY_CASH_SCENARIO_ONLY',snapshots=snapshots,receipts=ledger.receipts,
                final_snapshot=snapshots[-1],economic_pnl_cny=str(money(number(snapshots[-1]['nav_cny'])-capital)))


def cash_case(case,batches,orders,bars,calendar,catalog,terms,spec,slip):
    out = dict(case,slippage_bps=slip,initial_cash_cny=spec['capital_cny'],qualified_model_win_rate=None,
               real_brokerage_reconciliation=False,complete_event_coverage=False)
    stage = 'order_conversion'
    try:
        translated = physical_orders(batches,orders);out['orders'] = translated
        stage = 'legacy_terms';events = {}
        for key,t in terms.items():
            if t['tax_conflict'] or number(t['bonus_per_share']) or number(t['transfer_per_share']): continue
            events[key] = legacy_event(t)
        if any(key not in events for key in case['target_keys']): raise ValueError('Conflicting/unsupported legacy cash terms')
        stage = 'known_entitlements';selected = eligible_events(translated,catalog,events);out['events'] = selected
        if not set(map(tuple,case['target_keys'])) <= {(e['symbol'],e['ex_date']) for e in selected}: raise ValueError('Missing target entitlement')
        end = max([o['date'] for o in translated]+[e['pay_date'] for e in selected]);start = min(o['date'] for o in translated)
        after = calendar[calendar >= pd.Timestamp(end)]
        if after.empty: raise ValueError('Missing frozen payment calendar')
        sessions = calendar[(calendar >= pd.Timestamp(start)) & (calendar <= after[0])]
        out['sessions'] = [str(d.date()) for d in sessions]
        stage = 'raw_bars';check_bars(translated,bars,sessions)
        stage = 'historical_fee'
        for o in translated: legacy_fees(o['date'],o['symbol'],o['quantity'],1,o['side'])
        stage = 'ledger';out.update(replay(translated,bars,sessions,selected,spec['capital_cny'],slip))
    except ValueError as exc: out.update(status='REJECTED',rejection_stage=stage,reason=str(exc))
    return out


def run():
    spec = checked_spec();review = json.loads(REVIEW.read_text());DATA.mkdir(exist_ok=True);PUB.mkdir(exist_ok=True)
    for e in review['terms']:
        if sha(ROOT/e['source']['file']) != e['source']['sha256']: raise ValueError('Changed announced terms')
    for e in review['rights_contracts']:
        if sha(ROOT/e['listing_source']['file']) != e['listing_source']['sha256']: raise ValueError('Changed listing notice')
    f = review['fee_rule']
    if sha(ROOT/f['file']) != f['sha256']: raise ValueError('Changed historical fee source')
    terms = {(e['symbol'],e['ex_date']):e for e in review['terms']}
    rights = {(e['symbol'],e['ex_date']):e for e in review['rights_contracts']}
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());accounts = {};inputs = {}
    for rule in review['supporting_rules']:
        if sha(ROOT/rule['file']) != rule['sha256']: raise ValueError('Changed supporting primary rule')
        inputs[rule['file']] = rule['sha256']
    for a in sorted({t['account'] for t in spec['targets']}):
        frames = []
        for suffix in ['batches','orders']:
            name = a+'__'+suffix+'.csv';p = ROOT/'data_research/asr_v11'/name
            if sha(p) != v11['all_output_sha256'][name]: raise ValueError('Changed original account')
            inputs[str(p.relative_to(ROOT))] = sha(p);frames.append(pd.read_csv(p))
        accounts[a] = frames
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());bars = {}
    for symbol in sorted({t['symbol'] for t in spec['targets']}):
        entry = next(r for r in manifest['results'] if r['symbol'] == symbol)
        for f in [entry['bars']]+entry['receipts']:
            p = ROOT/'data_research/asr_v8'/f['file']
            if sha(p) != f['sha256']: raise ValueError('Changed raw input')
            inputs[str(p.relative_to(ROOT))] = sha(p)
        bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/entry['bars']['file']);bars[symbol]['date'] = pd.to_datetime(bars[symbol].date)
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date)).sort_values()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');contracts = [];cases = [];cash_targets = []
    for i,t in enumerate(spec['targets']):
        key = (t['symbol'],t['ex_date']);batches,orders = accounts[t['account']];orders = orders.assign(source_order_row=range(len(orders)))
        batch = batches[batches.batch_id == t['batch_id']].to_dict('records')
        if len(batch) != 1 or any(batch[0][k] != t[k] for k in ['symbol','entry_date','exit_date']): raise ValueError('Target batch differs')
        c = dict(t,target_index=i,account_allocation_verified=False,qualified_model_win_rate=None)
        try:
            converted = physical_orders(batch,orders);q = converted[0]['quantity'];c.update(original_quantity=q,original_order_rows=[o['source_order_row'] for o in converted])
            if key in rights:
                e = rights[key];bounds = allocation_bounds(q,e['subscription_ratio_per_old_share'])
                c.update(kind='rights',hypothetical_full_subscription=bounds,
                    conditional_subscription_cash_cny=str(money(number(bounds['theoretical_quantity'])*number(e['subscription_price_cny']))),
                    new_share_listing_date=e['new_share_listing_date'],listing_source_sha256=e['listing_source']['sha256'],
                    issuer_rounded_actual_ratio=e['actual_issuer_wide_ratio_rounded_per_old_share'],
                    blocker='account_subscription_payment_allocation_unverified',status='CONTRACT_ONLY_BLOCKED')
            else:
                e = terms[key]
                if number(e['bonus_per_share']) or number(e['transfer_per_share']):
                    c.update(kind='share_distribution',bonus=allocation_bounds(q,e['bonus_per_share']),transfer=allocation_bounds(q,e['transfer_per_share']),
                        announced_credit_date=e['new_share_listing_date'],new_share_listing_date=e['new_share_listing_date'],
                        announced_net_cash_cny=(str(money(q*number(e['announced_net_cash_per_share']))) if e['announced_net_cash_per_share'] is not None else None),
                        blocker='delivery_intraday_tax_basis_and_new_share_tax_age_unverified',status='CONTRACT_ONLY_BLOCKED')
                    if e['ex_date'] < '2015-09-08' and e['announced_net_cash_per_share'] is not None:
                        withheld = number(e['cash_per_share'])-number(e['announced_net_cash_per_share'])
                        c.update(announced_initial_withholding_cny=str(money(q*withheld)),
                            implied_taxable_base_per_old_share=str(withheld/Decimal('.05')),
                            implied_base_is_not_face_value_or_tax_age_proof=True,
                            announced_short_supplement_cny=str(money(q*number(e['announced_short_supplement_per_old_share']))))
                else:
                    c.update(kind='legacy_cash',status='CASH_CASES_BELOW',tax_conflict=e['tax_conflict']);cash_targets.append((i,t))
        except ValueError as exc: c.update(status='REJECTED',blocker=str(exc))
        contracts.append(c)
    # Every pure-cash target, including conflicting terms, remains in both modes.
    seen = set()
    for i,t in cash_targets:
        account,symbol = t['account'],t['symbol'];batches,orders = accounts[account];orders = orders.assign(source_order_row=range(len(orders)))
        slip = next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
        base = dict(account=account,symbol=symbol,target_indices=[i],target_keys=[(symbol,t['ex_date'])])
        batch = batches[batches.batch_id == t['batch_id']].to_dict('records')
        case = dict(base,case_id='isolated_'+str(i),mode='isolated',batch_ids=[t['batch_id']])
        cases.append(cash_case(case,batch,orders,bars[symbol],calendar,catalog[catalog.symbol == symbol],terms,spec,slip))
        comp = next(g for g in connected_components(batches[batches.symbol == symbol],spec['evidence_cutoff']) if t['batch_id'] in [b['batch_id'] for b in g])
        ids = tuple(sorted(int(b['batch_id']) for b in comp));signature = (account,symbol,ids)
        if signature in seen: continue
        seen.add(signature);members = [(j,x) for j,x in cash_targets if x['account'] == account and x['symbol'] == symbol and x['batch_id'] in ids]
        case = dict(base,case_id='cohort_'+str(i),mode='cohort',batch_ids=list(ids),target_indices=[j for j,x in members],target_keys=sorted({(symbol,x['ex_date']) for j,x in members}))
        cases.append(cash_case(case,comp,orders,bars[symbol],calendar,catalog[catalog.symbol == symbol],terms,spec,slip))
    dump(PUB/'contracts.json',contracts);dump(PUB/'cash_cases.json',cases)
    for name in ['rights_discovery.json','visual_manifest.json']: dump(PUB/name,json.loads((DATA/name).read_text()))
    dump(PUB/'http_manifest.json',json.loads((DATA/'http/manifest.json').read_text()))
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',preregistration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=len(contracts),event_count=spec['event_count'],
        contract_kinds=dict(Counter(c.get('kind','rejected') for c in contracts)),
        cash_case_counts={m:dict(Counter(c['status'] for c in cases if c['mode'] == m)) for m in ['isolated','cohort']},
        cash_rejection_reasons=dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED')),
        isolated_cash_counts_by_model={name:dict(Counter(c['status'] for c in cases if c['mode'] == 'isolated' and c['account'].split('__')[0] == name))
            for name in sorted({c['account'].split('__')[0] for c in cases})},
        right_listing_dates={e['symbol']:e['new_share_listing_date'] for e in review['rights_contracts']},
        no_shares_created_from_contract_bounds=True,model_retrained=False,new_market_backtest=False,qualified_win_rate=None,
        complete_event_coverage=False,original_overdue_batches_closed=0,live_trading_approved=False,
        source_input_sha256=inputs,review_sha256=sha(REVIEW),
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'contracts.json',PUB/'cash_cases.json',PUB/'rights_discovery.json',PUB/'visual_manifest.json',PUB/'http_manifest.json']},
        jev_review='UNAVAILABLE_NO_MCP_TOOL')
    dump(PUB/'summary.json',summary);print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
