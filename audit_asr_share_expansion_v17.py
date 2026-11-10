"""Independent decimal audit of all registered share actions and v16 controls."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import re
import subprocess

import pandas as pd
import pymupdf

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_actions_v13 import frozen_assets
from audit_asr_cash_v14 import component_for

PUB = ROOT/'reports_v3/asr_v17'
D = Decimal


def cents(x): return D(str(x)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def independent_transfer(case,frame):
    original = case['original_orders'];buy,sell = original;e = case['event'];symbol = case['symbol']
    q = D(buy['quantity']);added = q*D(e['transfer_per_share']);gross = cents(q*D(e['cash_per_share']))
    upfront = cents(q*D(e['cash_per_share'])*D('.05'));tax = cents(q*D(e['cash_per_share'])*D('.15'))
    assert q == int(q) > 0 and q % 100 == 0 and added == int(added) > 0 and D(sell['quantity']) == q
    assert D(e['bonus_per_share']) == 0 and D(e['cash_per_share']) > 0
    assert D(e['announced_net_cash_per_share']) == D(e['cash_per_share'])*D('.95')
    assert D(e['announced_short_supplement_per_old_share']) == D(e['cash_per_share'])*D('.15')
    assert buy['date'] <= e['record_date'] < e['ex_date'] == e['credit_date'] == e['first_trading_date'] < sell['date']
    assert (pd.Timestamp(sell['date'])-pd.Timestamp(buy['date'])).days <= 28
    actual = case['execution_orders'];assert actual == [buy,dict(sell,quantity=int(q+added))]
    cash = D(case['initial_cash_cny']);quantity = 0;active = paid = credited = False;locked = D(0);snapshots = [];receipts = []
    event_id = 'v17_cash_component_'+symbol
    def emit(day,kind,amount=0,**fields): receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(amount)),**fields))
    for day in case['sessions']:
        if day == e['ex_date']: active = True;emit(day,'dividend_receivable',event_id=event_id,gross=str(gross))
        for o in actual:
            if o['date'] != day: continue
            bar = frame.loc[day];assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
            assert D(str(bar.raw_open)) == D(o['original_raw_price']) > 0 and '2012-09-01' <= day < '2015-08-01'
            price = D(str(bar.raw_open))*(1+(1 if o['side'] == 'buy' else -1)*D(case['slippage_bps'])/10000)
            n = cents(D(o['quantity'])*price);fees = cents(max(D(5),n*D('.0003')))+cents(n*D('.0000255'))
            if o['side'] == 'buy':
                delta = -cents(D(o['quantity'])*price+fees);assert -delta <= cash;quantity = int(q)
            else:
                assert credited and quantity == int(q+added);fees += cents(n*D('.001'))
                delta = cents(D(o['quantity'])*price-fees);quantity = 0
            cash += delta;emit(day,o['side'],delta,symbol=symbol,quantity=o['quantity'],price=str(price),fees=str(fees))
            if o['side'] == 'buy': emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=int(q))
            else: emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=-int(q+added));locked = tax
        if active and not paid and day >= e['pay_date']:
            cash += gross-upfront;paid = True
            emit(day,'cash_dividend',gross-upfront,event_id=event_id,gross=str(gross),upfront_withholding=str(upfront),
                scheduled_date=e['pay_date'],credit_timing='conservative_session_close',withholding_is_scenario_not_account_receipt=True)
        if day == e['credit_date']:
            assert quantity == q;quantity = int(q+added);credited = True
            emit(day,'announced_transfer_close',symbol=symbol,quantity=int(added),allocation_is_scenario=True,
                new_share_tax_age_certified=False,account_receipt_verified=False)
        mark = D(0)
        if quantity:
            bar = frame.loc[day];assert bar.source_row_valid == True and D(str(bar.raw_close)) > 0;mark = quantity*D(str(bar.raw_close))
        reserve = tax if active else D(0);pending = gross-upfront if active and not paid else D(0)
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-reserve)),physical_shares={symbol:quantity},
            tax_shares={symbol:quantity},stock_value=str(cents(mark)),dividend_receivable=str(pending),dividend_tax_reserve=str(reserve),
            locked_tax=str(locked),nav_cny=str(cents(cash+mark+pending-reserve)),tax_reserve_is_upper_bound=False,
            upfront_withholding_scenario_cny=str(upfront if active else D(0))))
    assert credited and paid and quantity == 0 and receipts == case['receipts'],'Independent transfer/receipt mismatch'
    assert len(snapshots) == len(case['snapshots'])
    for a,b in zip(snapshots,case['snapshots']):
        for k,v in a.items():
            if k in ['date','physical_shares','tax_shares','tax_reserve_is_upper_bound']: assert v == b[k],k
            else: assert D(v) == D(b[k]),(k,v,b[k])
    assert case['final_snapshot'] == case['snapshots'][-1] and D(case['economic_pnl_cny']) == cents(cash-tax-case['initial_cash_cny'])
    assert not case['new_share_tax_age_certified'] and not case['new_share_tax_age_used_for_dividend'] and not case['account_allocation_verified']
    assert case['transferred_quantity'] == added and case['original_entitled_quantity'] == q
    return dict(case_id=case['case_id'],account=case['account'],symbol=symbol,original_quantity=int(q),transferred_quantity=int(added),
        full_exit_quantity=int(q+added),full_exit_is_odd_lot=bool((q+added)%100),gross_cash_cny=str(gross),upfront_withholding_cny=str(upfront),
        supplement_reserve_cny=str(tax),economic_pnl_cny=case['economic_pnl_cny'],snapshots=len(snapshots),receipts=len(receipts),arithmetic_error_cny='0.00')


def audit():
    sp = ROOT/'research/asr_v17_share_expansion.json'
    assert sp.read_bytes() == subprocess.check_output(['git','show','09b1b51:research/asr_v17_share_expansion.json'],cwd=ROOT)
    spec = json.loads(sp.read_text());old = json.loads((ROOT/'research/asr_v15_reviewed_legacy.json').read_text())
    terms = {(e['symbol'],e['ex_date']):e for e in old['terms'] if D(e['bonus_per_share']) or D(e['transfer_per_share'])}
    exp = pd.read_csv(ROOT/'data_research/asr_v13/holding_event_exposures.csv');cols = ['account','symbol','batch_id','entry_date','exit_date','record_date','ex_date']
    expected = {tuple(r) for r in exp[[tuple(x) in terms for x in exp[['symbol','ex_date']].itertuples(index=False,name=None)]][cols].itertuples(index=False,name=None)}
    assert expected == {tuple(t[k] for k in cols) for t in spec['targets']} and len(expected) == 21 and len(terms) == 7
    frozen,_ = frozen_assets(json.loads((ROOT/'research/asr_v13_action_identity.json').read_text()))
    for v in ['v14','v15','v16']:
        prior = json.loads((ROOT/('reports_v3/asr_'+v+'/evidence_audit.json')).read_text())
        for k in ['source_sha256','evidence_sha256']: frozen.update(prior[k])
    frozen.update(spec['frozen_sha256']);summary = json.loads((PUB/'summary.json').read_text())
    frozen.update(summary['source_input_sha256']);frozen.update(summary['output_sha256'])
    for p,h in frozen.items(): assert sha(ROOT/p) == h,p
    rp = ROOT/'research/asr_v17_reviewed_shares.json';review = json.loads(rp.read_text());assert sha(rp) == summary['review_sha256']
    assert {(r['symbol'],r['ex_date']) for r in review['events']} == set(terms)
    visuals = json.loads((PUB/'visual_manifest.json').read_text());assert visuals == review['visual_pages'] and len(visuals) == 14
    for v in visuals: assert sha(ROOT/v['file']) == v['source_sha256'] and sha(ROOT/v['image']) == v['image_sha256']
    for r in review['events']:
        t = terms[(r['symbol'],r['ex_date'])];assert r['source'] == t['source'] and sha(ROOT/t['source']['file']) == t['source']['sha256']
        assert r['announced_credit_date'] == r['first_trading_date'] == t['new_share_listing_date'] == t['ex_date']
        y,m,d = map(int,t['ex_date'].split('-'));date = f'{y}年{m}月{d}日'
        assert {p['field'] for p in r['proofs']} == {'announced_credit','first_trading_date'}
        for p in r['proofs']:
            tx = re.sub(r'\s+','',pymupdf.open(ROOT/t['source']['file'])[p['page']-1].get_text())
            assert p['quote'] in tx and date in p['quote']
            assert any(v['file'] == t['source']['file'] and v['page'] == p['page'] for v in visuals)
        code = 'BONUS_TAX_BASIS_ALLOCATION_UNSUPPORTED' if D(t['bonus_per_share']) else 'ZERO_CASH_TRANSFER_TAX_BASIS_UNVERIFIED' if D(t['cash_per_share']) == 0 else None
        assert r['rejection_code'] == code and r['supported_type'] == (code is None)
    assert review['supporting_rules'] == [old['fee_rule']]+old['supporting_rules']
    for r in review['supporting_rules']: assert sha(ROOT/r['file']) == r['sha256']
    cases = json.loads((PUB/'cases.json').read_text());assert len(cases) == 21;checks = [];controls = []
    previous_cases = json.loads((ROOT/'reports_v3/asr_v16/cases.json').read_text())
    calendar = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    for i,(t,c) in enumerate(zip(spec['targets'],cases)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i)
        batches = pd.read_csv(ROOT/'data_research/asr_v11'/(t['account']+'__batches.csv'));batch = batches[batches.batch_id == t['batch_id']].iloc[0]
        assert c['connected_component_batch_ids'] == component_for(batches[batches.symbol == t['symbol']],t['batch_id'],spec['evidence_cutoff']) == [t['batch_id']]
        orders = pd.read_csv(ROOT/'data_research/asr_v11'/(t['account']+'__orders.csv'),dtype=str).fillna('')
        rows = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1) == t['batch_id']];rows = rows[rows.filled_qty.map(D) > 0]
        assert len(rows) == len(c['original_orders']) == 2 and batch.closed
        q = D(rows[rows.side == 'buy'].iloc[0].filled_qty);assert q == t['original_quantity'] == int(q) > 0 and q%100 == 0
        for (idx,r),o in zip(rows.iterrows(),c['original_orders']):
            assert r.status == 'filled' and D(r.filled_qty) == D(r.requested_qty)
            assert (idx,r.date,r.side,r.symbol,int(q)) == tuple(o[k] for k in ['source_order_row','date','side','symbol','quantity'])
            assert D(r.raw_price) == D(o['original_raw_price'])
        e = terms[(t['symbol'],t['ex_date'])]
        for k in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share',
                  'announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict']: assert c['event'][k] == e[k]
        assert c['event']['primary_sha256'] == e['source']['sha256'] and c['event']['announcement_date'] == e['source']['published_date']
        assert c['slippage_bps'] == next(x['slippage_bps'] for x in v11['runs'] if x['id'] == t['account'])
        if D(e['bonus_per_share']) or D(e['cash_per_share']) == 0:
            code = 'BONUS_TAX_BASIS_ALLOCATION_UNSUPPORTED' if D(e['bonus_per_share']) else 'ZERO_CASH_TRANSFER_TAX_BASIS_UNVERIFIED'
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'scheme' and c['reason'] == code;continue
        assert c['status'] == 'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY'
        assert c['sessions'] == [d for d in calendar if t['entry_date'] <= d <= max(t['exit_date'],e['pay_date'])]
        entitlements = set()
        for x in catalog[catalog.symbol == t['symbol']].itertuples():
            if (t['entry_date'] <= x.record_date < t['exit_date'] if pd.notna(x.record_date) else t['entry_date'] < x.ex_date <= t['exit_date']): entitlements.add(x.ex_date)
        assert entitlements == {t['ex_date']}
        item = next(x for x in manifest['results'] if x['symbol'] == t['symbol'])
        frame = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');frame.index = frame.index.strftime('%Y-%m-%d')
        check = independent_transfer(c,frame);check['old_synthetic_pnl_cny'] = str(cents(batch.pnl))
        check['difference_cny'] = str(cents(D(check['economic_pnl_cny'])-cents(batch.pnl)));checks.append(check)
        if t['account'].startswith('asr__'):
            prior = next(x for x in previous_cases if x['account'] == t['account'] and x['symbol'] == t['symbol'])
            assert c['execution_orders'] == prior['execution_orders'] and c['snapshots'] == prior['snapshots']
            normalize = lambda rs:[{k:v for k,v in r.items() if k != 'event_id'} for r in rs]
            assert normalize(c['receipts']) == normalize(prior['receipts']) and c['economic_pnl_cny'] == prior['economic_pnl_cny']
            controls.append(dict(account=t['account'],symbol=t['symbol'],daily_snapshots=len(c['snapshots']),receipts=len(c['receipts']),numeric_error_cny='0.00',status='PASS_IDENTICAL_V16_CONTROL'))
    assert len(checks) == 12 and len(controls) == 3 and summary['case_counts'] == {'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY':12,'REJECTED':9}
    assert summary['independent_market_events_passed'] == 4 and summary['qualified_win_rate'] is None and summary['network_requests'] == 0
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks);dump(PUB/'v16_controls.json',controls)
    files = ['asr_share_expansion_v17.py','audit_asr_share_expansion_v17.py','test_share_expansion_v17.py','test_share_release_v17.py']
    result = dict(name='asr',status='PASS_SHARE_SCENARIOS_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),preregistration_commit='09b1b51',
        independent_targets=21,events=7,accepted_scenarios=12,rejected_scenarios=9,independent_market_events_passed=4,newly_evaluated_passed_associations=9,
        asr_control_associations=3,new_asr_passed_associations=0,identical_v16_controls=len(controls),control_error_cny='0.00',
        daily_snapshots=sum(c['snapshots'] for c in checks),receipts=sum(c['receipts'] for c in checks),full_odd_lot_exits=sum(c['full_exit_is_odd_lot'] for c in checks),
        arithmetic_error_cny='0.00',frozen_assets_and_inputs_checked=len(frozen),verified_visual_pages=len(visuals),network_requests=0,
        regression_tests=tests['tests_run'],qualified_win_rate=None,model_retrained=False,new_market_backtest=False,original_overdue_batches_closed=0,
        live_trading_approved=False,external_review='NOT_USED_USER_REQUEST',source_sha256={p:sha(ROOT/p) for p in files},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [sp,rp]+list(sorted(PUB.glob('*.json'))) if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
