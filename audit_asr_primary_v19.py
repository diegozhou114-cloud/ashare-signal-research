"""Independent source/component reconstruction and Decimal reconciliation for v19."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
import subprocess

import pandas as pd
import pymupdf

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_cash_v14 import component_for, independent_trace
from audit_asr_legacy_v15 import independent_cash
from audit_asr_share_expansion_v17 import independent_transfer

PUB = ROOT/'reports_v3/asr_v19'
D = Decimal


def tax_age_violations(orders,event):
    lots = [];violations = []
    for day in sorted({o['date'] for o in orders}|{event['record_date']}):
        net = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in orders if o['date'] == day)
        if net > 0: lots.append(dict(acquired=day,quantity=net,claim=0))
        elif net < 0:
            left = -net
            for lot in lots:
                q = min(left,lot['quantity']);affected = min(q,lot['claim'])
                age = (pd.Timestamp(day)-pd.Timestamp(lot['acquired'])).days
                if affected and age > 28: violations.append(dict(acquired=lot['acquired'],sale_date=day,quantity=affected,age_days=age))
                lot['claim'] -= affected;lot['quantity'] -= q;left -= q
            assert left == 0
        if day == event['record_date']:
            for lot in lots: lot['claim'] = lot['quantity']
    return violations


def verify_tax_rejection(case,event):
    ages = tax_age_violations(case['orders'],event)
    reason = {'legacy_cash':'Legacy supplement beyond verified 28-day scope',
              'modern_cash':'Tax disposal beyond verified short-term scope'}[case['event_kind']]
    assert case['rejection_stage'] == 'ledger_replay' and ages and case['reason'] == reason
    return ages


def audit():
    path = ROOT/'research/asr_v19_primary_settlement.json'
    assert path.read_bytes() == subprocess.check_output(['git','show','4c6b8b6:research/asr_v19_primary_settlement.json'],cwd=ROOT)
    spec = json.loads(path.read_text())
    for p,h in spec['frozen_sha256'].items(): assert sha(ROOT/p) == h,p
    summary = json.loads((PUB/'summary.json').read_text())
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h,p
    base = pd.read_csv(ROOT/'reports_v3/asr_v18/coverage.csv').fillna('')
    cols = ['account','symbol','batch_id','entry_date','exit_date','record_date','ex_date']
    pending = base[base.state.eq('PRIMARY_ACTION_NOT_REPLAYED_V11')]
    assert {tuple(r) for r in pending[cols].itertuples(index=False,name=None)} == {tuple(t[k] for k in cols) for t in spec['targets']}
    assert len(pending) == len(spec['targets']) == 34
    review_path = ROOT/'research/asr_v19_reviewed_primary.json';assert sha(review_path) == summary['review_sha256']
    review = json.loads(review_path.read_text());reviewed = {(r['symbol'],r['ex_date']):r for r in review['events']}
    assert set(reviewed) == {(t['symbol'],t['ex_date']) for t in spec['targets']} and len(reviewed) == 10
    modern = {(e['symbol'],e['ex_date']):e for e in json.loads((ROOT/'research/asr_v7_verified_cash_events.json').read_text())}
    legacy = {(e['symbol'],e['ex_date']):e for e in json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())['corporate_actions']}
    visuals = json.loads((PUB/'visual_manifest.json').read_text());assert visuals == review['visual_pages']
    for v in visuals: assert sha(ROOT/v['file']) == v['source_sha256'] and sha(ROOT/v['image']) == v['image_sha256']
    for key,r in reviewed.items():
        e = r['event'];source = modern[key] if r['regime'] == 'modern' else legacy[key]
        for field in ['symbol','announcement_date','record_date','ex_date','pay_date','primary_verified']: assert e[field] == source[field]
        assert not r['account_receipt_verified'] and e['primary_verified'] is True
        if r['regime'] == 'modern':
            for field in ['cash_per_share','bonus_per_share','transfer_per_share','reference_cash_per_share','primary_sha256']: assert e[field] == source[field]
        else:
            for field,old in [('cash_per_share','gross_cash_per_share'),('bonus_per_share','bonus_shares_per_share'),('transfer_per_share','capital_transfer_shares_per_share'),
                              ('announced_net_cash_per_share','announced_initial_cash_per_share_for_natural_person'),('announced_short_supplement_per_old_share','announced_short_term_additional_tax_per_share')]:
                assert e[field] == source[old]
            assert e['primary_sha256'] == source['primary_refs'][0]['sha256']
        assert r['source']['sha256'] == e['primary_sha256'] == sha(ROOT/r['source']['file'])
        with pymupdf.open(ROOT/r['source']['file']) as pdf:
            for p in r['proofs']:
                tx = re.sub(r'\s+','',pdf[p['page']-1].get_text())
                if 'quote' in p: assert p['quote'] in tx
                else: assert hashlib.sha256(tx.encode()).hexdigest() == p['normalized_page_text_sha256']
                assert any(v['file'] == r['source']['file'] and v['page'] == p['page'] for v in visuals)
                if p['scope'] in ['credit_date','first_trading_date']:
                    y,m,d = map(int,e['ex_date'].split('-'));assert f'{y}年{m}月{d}日' in p['quote']
                    assert e[p['scope']] == e['ex_date']
    cases = json.loads((PUB/'cases.json').read_text());assert len(cases) == 34;checks = [];rejections = []
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text());accounts = {};bars = {}
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text())
    calendar = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    for i,(t,c) in enumerate(zip(spec['targets'],cases)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i) and c['mode'] == 'cohort'
        account,symbol = t['account'],t['symbol'];r = reviewed[(symbol,t['ex_date'])];e = r['event']
        assert c['initial_cash_cny'] == 200000 and c['slippage_bps'] == next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
        if account not in accounts:
            accounts[account] = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+suffix+'.csv'),dtype=str).fillna('') for suffix in ['batches','orders']]
        batches,orders = accounts[account]
        typed = batches.copy();typed['batch_id'] = typed.batch_id.map(int);typed['exit_date'] = typed.exit_date.replace('',float('nan'))
        ids = component_for(typed[typed.symbol.eq(symbol)],t['batch_id'],spec['evidence_cutoff']);assert sorted(c['batch_ids']) == ids
        expected = []
        for bid in ids:
            b = batches[batches.batch_id.eq(str(bid))].iloc[0];assert b.closed == 'True'
            rows = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1).eq(bid)&orders.filled_qty.map(D).gt(0)]
            assert len(rows) == 2 and set(rows.side) == {'buy','sell'}
            q = D(rows[rows.side.eq('buy')].iloc[0].filled_qty);assert q == int(q) > 0 and q % 100 == 0
            for idx,o in rows.iterrows():
                assert o.status == 'filled' and D(o.filled_qty) == D(o.requested_qty)
                assert o.symbol == symbol and o.date == (b.entry_date if o.side == 'buy' else b.exit_date)
                expected.append((idx,o,int(q)))
        expected.sort(key=lambda x:x[0]);assert len(expected) == len(c['orders'])
        for (idx,o,q),actual in zip(expected,c['orders']):
            assert (idx,o.date,o.symbol,o.side,q,int(D(o.batch_id))) == tuple(actual[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            assert D(o.raw_price) == D(actual['original_raw_price'])
        assert next(o['quantity'] for o in c['orders'] if o['side'] == 'buy' and o['batch_id'] == t['batch_id']) == t['original_quantity']
        reason = None
        if D(e['bonus_per_share']): reason = 'BONUS_TAX_BASIS_ALLOCATION_UNSUPPORTED'
        elif D(e['transfer_per_share']):
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if o['date'] <= e['record_date'])
            added = D(held)*D(e['transfer_per_share'])
            if added != int(added): reason = 'FRACTIONAL_ALLOCATION_UNVERIFIED'
            elif len(c['orders']) != 2: reason = 'MULTI_BATCH_TRANSFER_UNSUPPORTED'
        elif r['regime'] == 'legacy' and symbol.startswith('sh'): reason = 'SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED'
        if reason:
            assert c['status'] == 'REJECTED' and c['reason'] == reason and c['rejection_stage'] == 'primary_terms'
            rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=reason,component_batches=len(ids)));continue
        expected_keys = set()
        for event in catalog[catalog.symbol.eq(symbol)].itertuples():
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if (o['date'] <= event.record_date if pd.notna(event.record_date) else o['date'] < event.ex_date))
            if held: expected_keys.add((symbol,event.ex_date))
        assert expected_keys == {(symbol,t['ex_date'])}
        assert c['events'] == [e]
        ages = tax_age_violations(c['orders'],e)
        if c['status'] == 'REJECTED':
            ages = verify_tax_rejection(c,e)
            rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=c['reason'],component_batches=len(ids),independent_tax_age_violations=ages));continue
        assert not ages
        if symbol not in bars:
            item = next(v for v in manifest['results'] if v['symbol'] == symbol)
            bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');bars[symbol].index = bars[symbol].index.strftime('%Y-%m-%d')
        if c['event_kind'] == 'modern_cash': check = independent_trace(c,bars[symbol],calendar);check['snapshots'] = check.pop('days')
        elif c['event_kind'] == 'legacy_cash': check = independent_cash(c,bars[symbol])
        else: check = independent_transfer(dict(c,original_orders=c['orders'],event=e),bars[symbol])
        old_pnl = sum((D(o['original_notional'])*(1 if o['side'] == 'sell' else -1)-sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax']) for o in c['orders']),D(0))
        check.update(account=account,symbol=symbol,component_batches=len(ids),economic_pnl_cny=c['economic_pnl_cny'],
            original_component_pnl_cny=str(old_pnl),difference_cny=str(D(c['economic_pnl_cny'])-old_pnl));checks.append(check)
    current = pd.read_csv(PUB/'coverage.csv').fillna('');assert len(current) == len(base) == 2038 and list(current.columns) == list(base.columns)
    keycols = ['account','batch_id','symbol','ex_date'];before = base.set_index(keycols);after = current.set_index(keycols)
    assert before.index.is_unique and after.index.is_unique and set(before.index) == set(after.index)
    case_map = {(c['account'],c['batch_id'],c['symbol'],c['ex_date']):c for c in cases}
    for key in before.index:
        a,b = before.loc[key],after.loc[key]
        if key not in case_map: assert a.equals(b);continue
        c = case_map[key];state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        for col in before.columns:
            if col not in ['state','history_json','current_refs_json','current_reasons_json']: assert a[col] == b[col]
        assert b.state == state
        old_h = json.loads(a.history_json);new_h = json.loads(b.history_json);assert new_h[:-1] == old_h and len(new_h) == len(old_h)+1
        h = new_h[-1];assert h == dict(version=19,artifact='reports_v3/asr_v19/cases.json',case_id=c['case_id'],mode='cohort',state=state,original_status=c['status'],reason=c.get('reason',''))
        assert json.loads(b.current_refs_json) == [h['artifact']+'#'+h['case_id']]
        assert json.loads(b.current_reasons_json) == ([c['reason']] if c['status'] == 'REJECTED' else [])
    states = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY',
              'PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY']
    assert set(summary['coverage_by_model']) == set(current.model)
    groups = [(summary['coverage'],current)]+[(summary['coverage_by_model'][m],g) for m,g in current.groupby('model')]
    for s,g in groups:
        assert s == dict(associations=len(g),distinct_events=len(g[['symbol','ex_date']].drop_duplicates()),
            state_counts={state:int(g.state.eq(state).sum()) for state in states},
            passed_events=len(g[g.state.eq('LOCAL_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()),
            primary_date_associations=int(g.date_primary_verified.eq(True).sum()))
    assert sum(len(json.loads(h)) for h in current.history_json) == 232
    assert summary['target_count'] == 34 and summary['event_count'] == 10
    assert summary['complete_component_batches'] == sum(len(c['batch_ids']) for c in cases)
    assert summary['multi_batch_components'] == sum(len(c['batch_ids']) > 1 for c in cases)
    assert summary['rejection_reasons'] == dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED'))
    assert summary['target_counts_by_model'] == {m:dict(Counter(c['status'] for c in cases if c['account'].split('__')[0] == m)) for m in ['asr','ridge']}
    assert summary['case_counts'] == dict(Counter(c['status'] for c in cases)) and summary['qualified_win_rate'] is None
    assert summary['original_overdue_batches_closed'] == 0 and not summary['new_market_backtest'] and not summary['model_retrained']
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks);dump(PUB/'rejection_checks.json',rejections)
    files = ['asr_primary_v19.py','audit_asr_primary_v19.py','test_primary_v19.py','test_primary_release_v19.py']
    result = dict(name='asr',status='PASS_COMPLETE_COMPONENT_SCENARIOS_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        targets=34,events=10,passed_scenarios=len(checks),rejected_scenarios=len(rejections),
        independent_snapshots=sum(c['snapshots'] for c in checks),independent_receipts=sum(c['receipts'] for c in checks),
        arithmetic_error_cny='0.00',coverage_rows_checked=2038,untouched_coverage_rows=2004,frozen_files=len(spec['frozen_sha256']),
        visual_pages=len(visuals),regression_tests=tests['tests_run'],qualified_win_rate=None,new_market_backtest=False,model_retrained=False,
        original_overdue_batches_closed=0,network_requests=0,external_review='NOT_USED_USER_REQUEST',
        source_sha256={p:sha(ROOT/p) for p in files},evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [path,review_path]+sorted(PUB.glob('*.json'))+[PUB/'coverage.csv'] if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
