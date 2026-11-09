"""Independent scope and decimal arithmetic; no production ledger/matcher calls."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_actions_v13 import frozen_assets

PUB = ROOT/'reports_v3/asr_v14'
REGISTRATION = '8e7a0f368938222577a9a969f80ddc63b1238b6b'
D = Decimal


def cents(value):
    return D(str(value)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def account_scope(spec):
    exposures = pd.read_csv(ROOT/'data_research/asr_v13/holding_event_exposures.csv')
    gates = pd.read_csv(ROOT/'reports_v3/asr_v13/term_scope_gates.csv')
    keys = set(gates[gates.existing_cash_only_ledger_type_scope][['symbol','ex_date']].itertuples(index=False,name=None))
    columns = ['account','symbol','batch_id','entry_date','exit_date','record_date','ex_date']
    rows = exposures[[tuple(x) in keys for x in exposures[['symbol','ex_date']].itertuples(index=False,name=None)]]
    expected = {tuple(r) for r in rows[columns].itertuples(index=False,name=None)}
    registered = {tuple(t[k] for k in columns) for t in spec['targets']}
    assert len(rows) == len(registered) == spec['target_count'] == 30 and expected == registered
    assert len(keys) == spec['event_count'] == 9
    return keys


def component_for(batches, batch_id, cutoff):
    # Reachability by all interval intersections, independent of the sorted sweep.
    data = batches.to_dict('records');chosen = {batch_id}
    while True:
        old = set(chosen)
        for a in data:
            if a['batch_id'] not in chosen: continue
            for b in data:
                ae = a['exit_date'] if pd.notna(a['exit_date']) else cutoff
                be = b['exit_date'] if pd.notna(b['exit_date']) else cutoff
                if max(a['entry_date'],b['entry_date']) <= min(ae,be): chosen.add(b['batch_id'])
        if chosen == old: return sorted(chosen)


def independent_trace(case, bars, calendar):
    """One-symbol account reconstructed directly from fixed orders and event terms."""
    symbol = case['symbol'];cash = cents(case['initial_cash_cny'])
    physical = [];tax = [];claims = [];snapshots = [];receipts = [];fees_rows = []
    orders = case['orders'];events = case['events'];start = min(o['date'] for o in orders)
    end = max([o['date'] for o in orders]+[e['pay_date'] for e in events])
    last = next(day for day in calendar if day >= end)
    sessions = [day for day in calendar if start <= day <= last]
    assert sessions == case['sessions']
    def receipt(day,kind,delta=0,**fields):
        receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(delta)),**fields))
    def reserve():
        return sum((cents(D(c['event']['cash_per_share'])*c['remaining']*D('.2'))+c['locked']
                    for c in claims if c['active']),D(0))
    for day in sessions:
        opening = sum(l['q'] for l in physical)
        for claim in claims:
            if not claim['active'] and day >= claim['event']['ex_date']:
                claim['active'] = True
                receipt(day,'dividend_receivable',event_id=claim['event']['event_id'],gross=str(claim['gross']))
        for order in [o for o in orders if o['date'] == day]:
            bar = bars.loc[day];q = order['quantity'];side = order['side']
            assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
            assert D(str(bar.raw_open)) == D(order['original_raw_price']) > 0
            price = D(str(bar.raw_open))*(1+D(case['slippage_bps'])*(1 if side == 'buy' else -1)/10000)
            notional = cents(q*price)
            commission = cents(max(D(5),notional*D('.0003')))
            transfer = cents(notional*(D('.00002') if day < '2022-04-29' else D('.00001')))
            stamp = cents(notional*(D('.001') if day < '2023-08-28' else D('.0005'))) if side == 'sell' else D('0.00')
            fees = commission+transfer+stamp
            if side == 'buy':
                assert q > 0 and q % 100 == 0 and cents(q*price+fees) <= max(D(0),cash-reserve())
                delta = -cents(q*price+fees);physical.append(dict(q=q,date=day))
            else:
                assert q > 0 and q <= sum(l['q'] for l in physical if l['date'] < day)
                left = q
                for lot in physical:
                    if lot['date'] >= day: continue
                    taken = min(lot['q'],left);lot['q'] -= taken;left -= taken
                assert left == 0
                delta = cents(q*price-fees)
            cash += delta
            receipt(day,side,delta,symbol=symbol,quantity=q,price=str(price),fees=str(fees))
            fees_rows.append(dict(date=day,side=side,quantity=q,notional=str(notional),commission=str(commission),
                                  transfer_fee=str(transfer),stamp_tax=str(stamp)))
        closing = sum(l['q'] for l in physical);net = closing-opening
        if net > 0: tax.append(dict(q=net,date=day))
        if net < 0:
            left = -net
            for i,lot in enumerate(tax):
                taken = min(left,lot['q'])
                for claim in claims:
                    if claim['lot'] != i: continue
                    entitled = min(taken,claim['remaining'])
                    if entitled:
                        assert (pd.Timestamp(day)-pd.Timestamp(lot['date'])).days <= 28
                        claim['remaining'] -= entitled
                        claim['locked'] += cents(D(claim['event']['cash_per_share'])*entitled*D('.2'))
                lot['q'] -= taken;left -= taken
            assert left == 0
        assert sum(l['q'] for l in tax) == closing
        for e in events:
            if e['record_date'] != day: continue
            for i,lot in enumerate(tax):
                if lot['q']:
                    claims.append(dict(event=e,lot=i,remaining=lot['q'],gross=cents(lot['q']*D(e['cash_per_share'])),
                                       locked=D(0),active=False,paid=False))
        if net: receipt(day,'daily_net_tax_position',symbol=symbol,net_quantity=net)
        for claim in claims:
            e = claim['event']
            if claim['active'] and not claim['paid'] and day >= e['pay_date']:
                claim['paid'] = True;cash += claim['gross']
                receipt(day,'cash_dividend',claim['gross'],event_id=e['event_id'],
                        scheduled_date=e['pay_date'],credit_timing='conservative_session_close')
        stock = D(0)
        if closing:
            assert day in bars.index and bars.loc[day].source_row_valid == True
            mark = D(str(bars.loc[day].raw_close));assert mark > 0;stock = closing*mark
        pending = sum((c['gross'] for c in claims if c['active'] and not c['paid']),D(0))
        withheld = reserve();locked = sum((c['locked'] for c in claims),D(0))
        uncertain = any(c['active'] and c['remaining'] and
                        (pd.Timestamp(day)-pd.Timestamp(tax[c['lot']]['date'])).days > 28 for c in claims)
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-withheld)),
            physical_shares={symbol:closing},tax_shares={symbol:closing},stock_value=str(cents(stock)),
            dividend_receivable=str(pending),dividend_tax_reserve=str(withheld),locked_tax=str(locked),
            tax_reserve_is_upper_bound=uncertain,nav_cny=str(cents(cash+stock+pending-withheld))))
    assert receipts == case['receipts'], 'Receipt sequence/value mismatch'
    assert len(snapshots) == len(case['snapshots'])
    for expected,actual in zip(snapshots,case['snapshots']):
        for k,v in expected.items():
            if k in ['date','physical_shares','tax_shares','tax_reserve_is_upper_bound']: assert v == actual[k],k
            else: assert D(v) == D(actual[k]),(k,v,actual[k])
    assert case['final_snapshot'] == case['snapshots'][-1]
    assert cents(D(snapshots[-1]['nav_cny'])-case['initial_cash_cny']) == D(case['economic_pnl_cny'])
    assert closing == 0 and all(c['paid'] and c['remaining'] == 0 for c in claims)
    gross = sum((c['gross'] for c in claims),D(0));reserve_final = D(snapshots[-1]['dividend_tax_reserve'])
    # Difference from the original synthetic ledger, separated by accounting cause.
    old_pnl = sum((D(o['original_notional'])*(1 if o['side'] == 'sell' else -1)-
        sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax']) for o in orders),D(0))
    notional_effect = sum(((D(f['notional'])-D(o['original_notional']))*(1 if o['side'] == 'sell' else -1)
                           for o,f in zip(orders,fees_rows)),D(0))
    fee_effect = sum((sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax'])-
                      sum(D(f[k]) for k in ['commission','transfer_fee','stamp_tax']) for o,f in zip(orders,fees_rows)),D(0))
    delta = D(case['economic_pnl_cny'])-old_pnl
    assert delta == notional_effect+fee_effect+gross-reserve_final
    return dict(case_id=case['case_id'],mode=case['mode'],days=len(snapshots),receipts=len(receipts),
        gross_cash_cny=str(gross),tax_reserve_cny=str(reserve_final),original_synthetic_pnl_cny=str(old_pnl),
        physical_scenario_pnl_cny=case['economic_pnl_cny'],pnl_difference_cny=str(delta),
        physical_notional_effect_cny=str(notional_effect),fee_effect_cny=str(fee_effect),
        fee_breakdown=fees_rows,arithmetic_error_cny='0.00')


def audit():
    spec_path = ROOT/'research/asr_v14_cash_settlement.json'
    assert spec_path.read_bytes() == subprocess.check_output(['git','show',REGISTRATION+':'+str(spec_path.relative_to(ROOT))],cwd=ROOT)
    spec = json.loads(spec_path.read_text())
    preserved,counts = frozen_assets(json.loads((ROOT/'research/asr_v13_action_identity.json').read_text()))
    preserved.update(spec['inputs_sha256']);preserved.update(spec['frozen_sha256'])
    summary = json.loads((PUB/'summary.json').read_text())
    for group in ['source_sha256','output_sha256']: preserved.update(summary[group])
    for p,digest in preserved.items(): assert sha(ROOT/p) == digest,p
    keys = account_scope(spec)
    review = json.loads((ROOT/'research/asr_v13_reviewed_actions.json').read_text())
    terms = {(e['symbol'],e['ex_date']):e for e in review['terms'] if (e['symbol'],e['ex_date']) in keys}
    rules = json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())
    for item in list(e['source'] for e in terms.values())+rules['rules']:
        assert sha(ROOT/item['file']) == item['sha256']
    cases = json.loads((PUB/'cases.json').read_text());cohorts = json.loads((PUB/'cohort_index.json').read_text())
    calendar = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());frames = {};raw = {};checks = []
    for c in cases:
        account,symbol = c['account'],c['symbol']
        if account not in frames:
            frames[account] = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+suffix+'.csv'),dtype=str).fillna('')
                               for suffix in ['batches','orders']]
        batches,original = frames[account];batch_ids = list(map(int,batches.batch_id))
        selected = batches[[i in c['batch_ids'] for i in batch_ids]]
        assert len(selected) == len(c['batch_ids'])
        targets = [spec['targets'][i] for i in c['target_indices']]
        assert all(t['account'] == account and t['symbol'] == symbol and t['batch_id'] in c['batch_ids'] for t in targets)
        assert sorted(c['target_events']) == sorted({'v14_'+t['symbol']+'_'+t['ex_date'] for t in targets})
        assert c['slippage_bps'] == next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
        if c['mode'] == 'isolated': assert c['batch_ids'] == [targets[0]['batch_id']] and len(targets) == 1
        else:
            typed = pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__batches.csv'))
            expected_ids = component_for(typed[typed.symbol == symbol],targets[0]['batch_id'],spec['evidence_cutoff'])
            assert expected_ids == sorted(c['batch_ids'])
        # Independently reconstruct every converted row from decimal CSV receipts.
        expected = []
        for b in selected.to_dict('records'):
            rows = original[(original.batch_id.map(lambda x:int(D(x)) if x else -1) == int(b['batch_id'])) &
                            (original.filled_qty.map(D) > 0)]
            assert b['closed'] == 'True' and b['exit_date'] and len(rows) == 2
            buy = rows[rows.side == 'buy'].iloc[0];sell = rows[rows.side == 'sell'].iloc[0]
            assert buy.date == b['entry_date'] < sell.date == b['exit_date']
            q = D(buy.filled_qty);assert q == int(q) > 0 and q % 100 == 0
            for idx,r in rows.iterrows():
                assert r.status == 'filled' and D(r.requested_qty) == D(r.filled_qty)
                expected.append((idx,r,int(q)))
        expected.sort(key=lambda x:x[0]);assert len(expected) == len(c['orders'])
        for (idx,r,q),o in zip(expected,c['orders']):
            assert (idx,r.date,r.symbol,r.side,q,int(D(r.batch_id))) == tuple(o[k] for k in
                ['source_order_row','date','symbol','side','quantity','batch_id'])
            for old,new in [('filled_qty','original_filled_qty'),('requested_qty','original_requested_qty'),
                            ('raw_price','original_raw_price'),('execution_price','original_execution_price'),
                            ('notional','original_notional'),('commission','original_commission'),
                            ('transfer_fee','original_transfer_fee'),('stamp_tax','original_stamp_tax')]:
                # CSV loaded as float by production: fractional synthetic quantity may lose <1e-10 share.
                assert abs(D(r[old])-D(o[new])) <= (D('0.0000000001') if old in ['filled_qty','requested_qty'] else D('0.000000001'))
        expected_keys = set()
        for e in catalog[catalog.symbol == symbol].itertuples():
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders']
                       if (o['date'] <= e.record_date if pd.notna(e.record_date) else o['date'] < e.ex_date))
            if held: expected_keys.add((symbol,e.ex_date))
        assert expected_keys <= keys
        assert expected_keys == {(e['symbol'],e['ex_date']) for e in c['events']}
        for e in c['events']:
            t = terms[(symbol,e['ex_date'])]
            assert e['event_id'] == 'v14_'+symbol+'_'+e['ex_date']
            for key in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share']:
                assert e[key] == t[key]
            assert e['primary_sha256'] == t['source']['sha256'] and e['announcement_date'] == t['source']['published_date']
            assert e['primary_verified'] is True and t['primary_terms_reviewed'] is True and not t['full_action_verified']
        if symbol not in raw:
            item = next(r for r in manifest['results'] if r['symbol'] == symbol)
            path = ROOT/'data_research/asr_v8'/item['bars']['file'];assert sha(path) == item['bars']['sha256']
            raw[symbol] = pd.read_parquet(path).set_index('date');raw[symbol].index = raw[symbol].index.strftime('%Y-%m-%d')
        assert c['status'] == 'PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST'
        checks.append(independent_trace(c,raw[symbol],calendar))
    for mode in ['isolated','cohort']:
        indices = [i for c in cases if c['mode'] == mode for i in c['target_indices']]
        assert Counter(indices) == Counter(range(30))
    assert len({c['case_id'] for c in cases}) == len(cases) == 60
    for c in cohorts:
        found = next(r for r in cases if r['case_id'] == c['case_id'])
        assert all(found[k] == v for k,v in c.items())
    assert len(cohorts) == summary['cohort_count'] == 30 and sum(len(c['batch_ids']) for c in cohorts) == 30
    assert summary['case_counts'] == {mode:dict(Counter(c['status'] for c in cases if c['mode'] == mode)) for mode in ['isolated','cohort']}
    assert summary['qualified_win_rate'] is None and not summary['complete_event_coverage']
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks)
    by_id = {r['case_id']:r for r in checks};comparison = []
    for c in cases:
        if c['mode'] != 'isolated': continue
        row = {k:v for k,v in by_id[c['case_id']].items() if k not in ['fee_breakdown','days','receipts','mode']}
        row.update(account=c['account'],symbol=c['symbol'],ex_date=c['events'][0]['ex_date'],
                   physical_quantity=c['orders'][0]['quantity'],
                   original_synthetic_sell_quantity=c['orders'][1]['original_filled_qty'])
        comparison.append(row)
    pd.DataFrame(comparison).to_csv(PUB/'comparisons.csv',index=False)
    value = dict(name='asr',status='PASS_LOCAL_CASH_ACCOUNTING_FULL_MODEL_BLOCKED',
        audited_at=datetime.now(timezone.utc).isoformat(),preregistration_commit=REGISTRATION,
        frozen_assets_and_inputs_checked=len(preserved),old_account_output_counts=counts,
        targets_independently_derived=30,events=9,isolated_cases=30,connected_symbol_cases=30,
        connected_cases_with_multiple_batches=0,independent_daily_snapshots=sum(r['days'] for r in checks),
        independent_receipts=sum(r['receipts'] for r in checks),arithmetic_error_cny='0.00',
        regression_tests=tests['tests_run'],complete_event_coverage=False,qualified_win_rate=None,
        original_overdue_batches_closed=0,model_retrained=False,new_market_backtest=False,
        live_trading_approved=False,jev_review='UNAVAILABLE_NO_MCP_TOOL',
        source_sha256={p:sha(ROOT/p) for p in ['asr_cash_v14.py','audit_asr_cash_v14.py','test_cash_v14.py','test_cash_release_v14.py']},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [spec_path,PUB/'summary.json',PUB/'cases.json',
            PUB/'cohort_index.json',PUB/'arithmetic_checks.json',PUB/'comparisons.csv',PUB/'test_results.json']})
    dump(PUB/'evidence_audit.json',value);print(json.dumps(value,ensure_ascii=False,indent=2));return value


if __name__ == '__main__': audit()
