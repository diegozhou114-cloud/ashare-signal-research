"""Independent original-order, public-rule and decimal transfer scenario audit."""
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

PUB = ROOT/'reports_v3/asr_v16'
D = Decimal


def cents(value): return D(str(value)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def independent_transfer(case, frame):
    symbol = case['symbol'];original = case['original_orders'];buy,sell = original
    q = D(buy['quantity']);event = case['event'];cash = D(case['initial_cash_cny']);receipts = [];snapshots = []
    assert q == int(q) > 0 and q % 100 == 0 and D(sell['quantity']) == q
    assert [o['side'] for o in original] == ['buy','sell']
    assert symbol == 'sz002502' and event['transfer_per_share'] == '1' and D(event['bonus_per_share']) == 0
    assert buy['date'] <= event['record_date'] < event['credit_date'] < sell['date']
    assert (pd.Timestamp(sell['date'])-pd.Timestamp(buy['date'])).days <= 28
    assert event['new_share_listing_date'] == event['ex_date'] == event['credit_date'] == '2014-05-09'
    gross = cents(q*D('.1'));upfront = cents(q*D('.005'));tax = cents(q*D('.015'))
    assert D(event['cash_per_share']) == D('.1') and D(event['announced_net_cash_per_share']) == D('.095')
    assert D(event['announced_short_supplement_per_old_share']) == D('.015')
    actual = case['execution_orders'];assert len(actual) == 2
    assert actual[0] == buy and actual[1] == dict(sell,quantity=int(q)*2)
    def emit(day,kind,amount=0,**fields): receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(amount)),**fields))
    quantity = 0;active = False;paid = False;credited = False;locked = D(0)
    for day in case['sessions']:
        if day == event['ex_date']:
            active = True;emit(day,'dividend_receivable',event_id='v16_cash_component_'+symbol,gross=str(gross))
        for o in actual:
            if day != o['date']: continue
            b = frame.loc[day];assert b.source_row_valid == True and b.is_suspended == False and b.is_st == False
            assert D(str(b.raw_open)) == D(o['original_raw_price']) > 0
            sign = 1 if o['side'] == 'buy' else -1
            price = D(str(b.raw_open))*(1+sign*D(case['slippage_bps'])/10000);n = cents(D(o['quantity'])*price)
            fees = cents(max(D(5),n*D('.0003')))+cents(n*D('.0000255'))
            if o['side'] == 'buy':
                delta = -cents(D(o['quantity'])*price+fees);assert -delta <= cash;quantity = int(q)
            else:
                assert credited and quantity == int(q)*2;fees += cents(n*D('.001'))
                delta = cents(D(o['quantity'])*price-fees);quantity = 0
            cash += delta;emit(day,o['side'],delta,symbol=symbol,quantity=o['quantity'],price=str(price),fees=str(fees))
            if o['side'] == 'buy': emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=int(q))
            else: emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=-int(q)*2);locked = tax
        if active and not paid and day >= event['pay_date']:
            cash += gross-upfront;paid = True
            emit(day,'cash_dividend',gross-upfront,event_id='v16_cash_component_'+symbol,gross=str(gross),
                upfront_withholding=str(upfront),scheduled_date=event['pay_date'],credit_timing='conservative_session_close',
                withholding_is_scenario_not_account_receipt=True)
        if day == event['credit_date']:
            assert quantity == q;quantity = int(q)*2;credited = True
            emit(day,'announced_transfer_close',symbol=symbol,quantity=int(q),allocation_is_scenario=True,
                new_share_tax_age_certified=False,account_receipt_verified=False)
        mark = D(0)
        if quantity:
            b = frame.loc[day];assert b.source_row_valid == True and D(str(b.raw_close)) > 0
            mark = D(str(b.raw_close))*quantity
        reserve = tax if active else D(0);pending = gross-upfront if active and not paid else D(0)
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-reserve)),physical_shares={symbol:quantity},
            tax_shares={symbol:quantity},stock_value=str(cents(mark)),dividend_receivable=str(pending),
            dividend_tax_reserve=str(reserve),locked_tax=str(locked),nav_cny=str(cents(cash+mark+pending-reserve)),
            upfront_withholding_scenario_cny=str(upfront if active else D(0)),tax_reserve_is_upper_bound=False))
    assert paid and credited and quantity == 0
    assert receipts == case['receipts'],'Independent receipt mismatch'
    assert len(snapshots) == len(case['snapshots'])
    for a,b in zip(snapshots,case['snapshots']):
        for k,v in a.items():
            if k in ['date','physical_shares','tax_shares','tax_reserve_is_upper_bound']: assert v == b[k],k
            else: assert D(v) == D(b[k]),(k,v,b[k])
    pnl = cents(cash-tax-D(case['initial_cash_cny']))
    assert D(case['economic_pnl_cny']) == pnl and case['final_snapshot'] == case['snapshots'][-1]
    assert not case['new_share_tax_age_certified'] and not case['new_share_tax_age_used_for_dividend']
    assert not case['account_allocation_verified'] and case['transferred_quantity'] == case['original_entitled_quantity'] == q
    return dict(case_id=case['case_id'],account=case['account'],original_quantity=int(q),transferred_quantity=int(q),
        gross_cash_cny=str(gross),upfront_withholding_cny=str(upfront),supplement_reserve_cny=str(tax),
        economic_pnl_cny=str(pnl),snapshots=len(snapshots),receipts=len(receipts),arithmetic_error_cny='0.00')


def audit():
    sp = ROOT/'research/asr_v16_targeted_settlement.json'
    assert sp.read_bytes() == subprocess.check_output(['git','show','f8febd4:research/asr_v16_targeted_settlement.json'],cwd=ROOT)
    spec = json.loads(sp.read_text());prior = json.loads((ROOT/'research/asr_v15_legacy_distribution.json').read_text())
    assert spec['targets'] == [t for t in prior['targets'] if t['account'].startswith('asr__')] and len(spec['targets']) == 6
    frozen,_ = frozen_assets(json.loads((ROOT/'research/asr_v13_action_identity.json').read_text()))
    for version in ['v14','v15']:
        a = json.loads((ROOT/('reports_v3/asr_'+version+'/evidence_audit.json')).read_text())
        for k in ['source_sha256','evidence_sha256']: frozen.update(a[k])
    frozen.update(spec['frozen_sha256'])
    old_summary = json.loads((ROOT/'reports_v3/asr_v15/summary.json').read_text());frozen.update(old_summary['source_input_sha256'])
    summary = json.loads((PUB/'summary.json').read_text());frozen.update(summary['source_input_sha256']);frozen.update(summary['output_sha256'])
    for p,h in frozen.items(): assert sha(ROOT/p) == h,p
    rp = ROOT/'research/asr_v16_reviewed_targeted.json';review = json.loads(rp.read_text());assert sha(rp) == summary['review_sha256']
    for source in review['sources']:
        assert sha(ROOT/source['file']) == source['sha256']
        if 'directory_file' in source:
            assert sha(ROOT/source['directory_file']) == source['directory_sha256']
            data = json.loads((ROOT/source['directory_file']).read_text());rows = data['announcements']
            assert len(rows) == data['totalAnnouncement'] and all(r['secCode'] == '600270' for r in rows)
            assert source['announcement_id'] in {r['announcementId'] for r in rows}
    for p in review['proofs']:
        assert sha(ROOT/p['source_file']) == p['source_sha256']
        text = re.sub(r'\s+','',pymupdf.open(ROOT/p['source_file'])[p['page']-1].get_text());assert p['quote'] in text
    assert review['transfer']['announced_credit_date'] == review['transfer']['announced_first_trading_date'] == '2014-05-09'
    assert not review['sh_fee']['explicit_face_amount_verified'] and not review['sh_fee']['investor_total_fee_verified']
    visuals = json.loads((PUB/'visual_manifest.json').read_text());assert visuals == review['visual_pages']
    for v in visuals: assert sha(ROOT/v['file']) == v['source_sha256'] and sha(ROOT/v['image']) == v['image_sha256']
    http = json.loads((PUB/'http_manifest.json').read_text());assert len(http) <= spec['collection']['maximum_requests']
    for r in http:
        if 'file' in r: assert sha(ROOT/'data_research/asr_v16/http'/r['file']) == r['sha256']
    assert sum(r.get('file','').endswith('.pdf') for r in http) <= spec['collection']['max_documents']
    cases = json.loads((PUB/'cases.json').read_text());assert len(cases) == 6;checks = []
    calendar = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    old_terms = json.loads((ROOT/'research/asr_v15_reviewed_legacy.json').read_text())['terms']
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    for i,(t,c) in enumerate(zip(spec['targets'],cases)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i)
        batches = pd.read_csv(ROOT/'data_research/asr_v11'/(t['account']+'__batches.csv'))
        batch = batches[batches.batch_id == t['batch_id']].iloc[0]
        assert c['connected_component_batch_ids'] == component_for(batches[batches.symbol == t['symbol']],t['batch_id'],prior['evidence_cutoff']) == [t['batch_id']]
        orders = pd.read_csv(ROOT/'data_research/asr_v11'/(t['account']+'__orders.csv'),dtype=str).fillna('')
        rows = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1) == t['batch_id']];rows = rows[rows.filled_qty.map(D) > 0]
        assert len(rows) == 2 and batch.closed
        buy = rows[rows.side == 'buy'].iloc[0];q = D(buy.filled_qty)
        assert q == int(q) > 0 and q % 100 == 0
        for (idx,r),o in zip(rows.iterrows(),c['original_orders']):
            assert r.status == 'filled' and D(r.filled_qty) == D(r.requested_qty)
            assert (idx,r.date,r.side,r.symbol,int(q)) == tuple(o[k] for k in ['source_order_row','date','side','symbol','quantity'])
            assert D(r.raw_price) == D(o['original_raw_price'])
        if t['symbol'] == 'sh600270':
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'historical_fee'
            assert c['known_fee_basis']['face_value_cny'] is None and not c['known_fee_basis']['minimum_verified'];continue
        term = next(e for e in old_terms if e['symbol'] == t['symbol'] and e['ex_date'] == t['ex_date'])
        for k in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share',
                  'announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict','new_share_listing_date']:
            assert c['event'][k] == term[k]
        assert c['event']['primary_sha256'] == term['source']['sha256'] and c['event']['announcement_date'] == term['source']['published_date']
        assert c['slippage_bps'] == next(r['slippage_bps'] for r in v11['runs'] if r['id'] == t['account'])
        assert c['sessions'] == [d for d in calendar if t['entry_date'] <= d <= max(t['exit_date'],term['pay_date'])]
        entitlements = set()
        for e in catalog[catalog.symbol == t['symbol']].itertuples():
            if (t['entry_date'] <= e.record_date < t['exit_date'] if pd.notna(e.record_date) else t['entry_date'] < e.ex_date <= t['exit_date']):
                entitlements.add(e.ex_date)
        assert entitlements == {t['ex_date']} and c['status'] == 'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY'
        item = next(x for x in manifest['results'] if x['symbol'] == t['symbol'])
        frame = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');frame.index = frame.index.strftime('%Y-%m-%d')
        check = independent_transfer(c,frame);check['old_synthetic_pnl_cny'] = str(cents(batch.pnl))
        check['difference_cny'] = str(cents(D(check['economic_pnl_cny'])-cents(batch.pnl)));checks.append(check)
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    assert summary['passed_scenarios'] == len(checks) == 3 and summary['rejected'] == 3
    assert summary['independent_market_events_passed'] == 1 and summary['qualified_win_rate'] is None
    dump(PUB/'arithmetic_checks.json',checks)
    files = ['asr_collect_targeted_v16.py','asr_targeted_v16.py','audit_asr_targeted_v16.py','test_targeted_v16.py','test_targeted_release_v16.py']
    result = dict(name='asr',status='PASS_TARGETED_SCENARIOS_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='f8febd4',independent_targets=6,accepted_scenarios=3,rejected_scenarios=3,independent_market_events_passed=1,
        daily_snapshots=sum(x['snapshots'] for x in checks),receipts=sum(x['receipts'] for x in checks),arithmetic_error_cny='0.00',
        frozen_assets_and_inputs_checked=len(frozen),verified_visual_pages=len(visuals),http_attempts=len(http),http_failures=sum(not r['ok'] for r in http),
        regression_tests=tests['tests_run'],qualified_win_rate=None,win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        original_overdue_batches_closed=0,live_trading_approved=False,external_review='NOT_USED_USER_REQUEST',
        source_sha256={p:sha(ROOT/p) for p in files},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [sp,rp]+list(sorted(PUB.glob('*.json'))) if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
