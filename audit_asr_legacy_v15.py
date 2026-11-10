"""Independent legacy cash, source-page, contract and frozen-scope audit."""
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal,ROUND_HALF_UP,ROUND_FLOOR,ROUND_CEILING
import json
import re
import subprocess

import pandas as pd
import pymupdf

from asr_reference_ingest import ROOT,dump,sha
from audit_asr_actions_v13 import frozen_assets
from audit_asr_cash_v14 import component_for

PUB = ROOT/'reports_v3/asr_v15'
D = Decimal


def cents(x): return D(str(x)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def independent_cash(case,frame):
    symbol = case['symbol'];cash = D(case['initial_cash_cny']);physical = [];tax = [];claims = [];receipts = [];snapshots = []
    def emit(day,kind,amount=0,**fields): receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(amount)),**fields))
    def reserve(): return sum((cents(c['remaining']*D(c['event']['cash_per_share'])*D('.15'))+c['locked'] for c in claims if c['active']),D(0))
    for day in case['sessions']:
        before = sum(q for acquired,q in physical)
        for c in claims:
            if not c['active'] and day >= c['event']['ex_date']:
                c['active'] = True;emit(day,'dividend_receivable',event_id=c['event']['event_id'],gross=str(c['gross']))
        for o in case['orders']:
            if o['date'] != day: continue
            bar = frame.loc[day];q = o['quantity'];side = o['side']
            assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
            assert D(str(bar.raw_open)) == D(o['original_raw_price']) > 0
            assert symbol.startswith('sz') and '2012-09-01' <= day < '2015-08-01'
            p = D(str(bar.raw_open))*(1+D(case['slippage_bps'])*(1 if side == 'buy' else -1)/10000)
            n = cents(q*p);fees = cents(max(D(5),n*D('.0003')))+cents(n*D('.0000255'))
            if side == 'sell': fees += cents(n*D('.001'))
            if side == 'buy':
                delta = -cents(q*p+fees)
                assert q > 0 and q % 100 == 0 and -delta <= max(D(0),cash-reserve())
                physical.append([day,q])
            else:
                assert q > 0 and q <= sum(n for a,n in physical if a < day)
                left = q
                for lot in physical:
                    if lot[0] >= day: continue
                    take = min(left,lot[1]);lot[1] -= take;left -= take
                assert left == 0;delta = cents(q*p-fees)
            cash += delta;emit(day,side,delta,symbol=symbol,quantity=q,price=str(p),fees=str(fees))
        after = sum(q for a,q in physical);net = after-before
        if net > 0: tax.append([day,net])
        elif net < 0:
            left = -net
            for i,lot in enumerate(tax):
                take = min(left,lot[1])
                for c in claims:
                    if c['lot'] != i: continue
                    affected = min(take,c['remaining'])
                    if affected:
                        assert (pd.Timestamp(day)-pd.Timestamp(lot[0])).days <= 28
                        c['remaining'] -= affected;c['locked'] += cents(affected*D(c['event']['cash_per_share'])*D('.15'))
                lot[1] -= take;left -= take
            assert left == 0
        assert sum(q for a,q in tax) == after
        for e in case['events']:
            if e['record_date'] != day: continue
            for i,(a,q) in enumerate(tax):
                if q:
                    gross = cents(q*D(e['cash_per_share']));upfront = cents(q*D(e['cash_per_share'])*D('.05'))
                    claims.append(dict(event=e,lot=i,remaining=q,gross=gross,upfront=upfront,locked=D(0),active=False,paid=False))
        if net: emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=net)
        for c in claims:
            e = c['event']
            if c['active'] and not c['paid'] and day >= e['pay_date']:
                net_cash = c['gross']-c['upfront'];cash += net_cash;c['paid'] = True
                emit(day,'cash_dividend',net_cash,event_id=e['event_id'],gross=str(c['gross']),upfront_withholding=str(c['upfront']),
                    scheduled_date=e['pay_date'],credit_timing='conservative_session_close',withholding_is_scenario_not_account_receipt=True)
        stock = D(0)
        if after:
            assert frame.loc[day].source_row_valid == True
            mark = D(str(frame.loc[day].raw_close));assert mark > 0;stock = after*mark
        pending = sum((c['gross']-c['upfront'] for c in claims if c['active'] and not c['paid']),D(0))
        liability = reserve();locked = sum((c['locked'] for c in claims),D(0))
        uncertain = any(c['active'] and c['remaining'] and (pd.Timestamp(day)-pd.Timestamp(tax[c['lot']][0])).days > 28 for c in claims)
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-liability)),physical_shares={symbol:after},
            tax_shares={symbol:after},stock_value=str(cents(stock)),dividend_receivable=str(pending),
            dividend_tax_reserve=str(liability),locked_tax=str(locked),nav_cny=str(cents(cash+stock+pending-liability)),
            upfront_withholding_scenario_cny=str(sum((c['upfront'] for c in claims if c['active']),D(0))),tax_reserve_is_upper_bound=uncertain))
    assert receipts == case['receipts'],'Receipt sequence/amount mismatch'
    assert len(snapshots) == len(case['snapshots'])
    for a,b in zip(snapshots,case['snapshots']):
        for k,v in a.items():
            if k in ['date','physical_shares','tax_shares','tax_reserve_is_upper_bound']: assert v == b[k],k
            else: assert D(v) == D(b[k]),(k,v,b[k])
    assert case['final_snapshot'] == case['snapshots'][-1] and after == 0
    assert all(c['paid'] and c['remaining'] == 0 for c in claims)
    assert cents(D(snapshots[-1]['nav_cny'])-case['initial_cash_cny']) == D(case['economic_pnl_cny'])
    return dict(case_id=case['case_id'],snapshots=len(snapshots),receipts=len(receipts),
        gross_cash_cny=str(sum((c['gross'] for c in claims),D(0))),
        upfront_withholding_cny=str(sum((c['upfront'] for c in claims),D(0))),supplement_reserve_cny=str(reserve()),
        economic_pnl_cny=case['economic_pnl_cny'],arithmetic_error_cny='0.00')


def audit():
    spec_path = ROOT/'research/asr_v15_legacy_distribution.json';original = subprocess.check_output(['git','show','07b07d9:research/asr_v15_legacy_distribution.json'],cwd=ROOT)
    assert spec_path.read_bytes() == original;spec = json.loads(original)
    frozen,_ = frozen_assets(json.loads((ROOT/'research/asr_v13_action_identity.json').read_text()))
    for k in ['inputs_sha256','frozen_sha256']: frozen.update(spec[k])
    v14 = json.loads((ROOT/'reports_v3/asr_v14/evidence_audit.json').read_text())
    for k in ['source_sha256','evidence_sha256']: frozen.update(v14[k])
    summary = json.loads((PUB/'summary.json').read_text())
    for k in ['source_input_sha256','output_sha256']: frozen.update(summary[k])
    for p,h in frozen.items(): assert sha(ROOT/p) == h,p
    review_path = ROOT/'research/asr_v15_reviewed_legacy.json';assert sha(review_path) == summary['review_sha256'];review = json.loads(review_path.read_text())
    old = json.loads((ROOT/'research/asr_v13_reviewed_actions.json').read_text());gates = pd.read_csv(ROOT/'reports_v3/asr_v13/term_scope_gates.csv')
    keys = set(gates[~gates.existing_cash_only_ledger_type_scope][['symbol','ex_date']].itertuples(index=False,name=None))
    keys |= {(e['symbol'],e['ex_date']) for e in old['rights_contracts']}
    assert keys == {(e['symbol'],e['ex_date']) for e in spec['event_keys']} and len(keys) == 19
    exp = pd.read_csv(ROOT/'data_research/asr_v13/holding_event_exposures.csv');cols = ['account','symbol','batch_id','entry_date','exit_date','record_date','ex_date']
    expected = {tuple(r) for r in exp[[tuple(t) in keys for t in exp[['symbol','ex_date']].itertuples(index=False,name=None)]][cols].itertuples(index=False,name=None)}
    assert expected == {tuple(t[k] for k in cols) for t in spec['targets']} and len(expected) == 57
    # Verbatim quotes and visual receipts, including unchanged old source pages.
    pages = 0
    for receipt in review['visual_pages']:
        assert sha(ROOT/receipt['file']) == receipt['source_sha256'] and sha(ROOT/receipt['image']) == receipt['image_sha256'];pages += 1
    for e in review['terms']:
        previous = next(x for x in old['terms'] if (x['symbol'],x['ex_date']) == (e['symbol'],e['ex_date']))
        assert all(e[k] == v for k,v in previous.items()),'Old terms changed'
        assert not e['account_credit_and_tax_debit_verified']
        doc = pymupdf.open(ROOT/e['source']['file'])
        for proof in e['rule_proofs']:
            tx=''.join(re.sub(r'\s+','',doc[p-1].get_text()) for p in proof['pages'])
            assert re.sub(r'\s+','',proof['quote']) in tx
        if not e['tax_conflict'] and e['ex_date'] < '2015-09-08':
            assert D(e['cash_per_share'])-D(e['announced_net_cash_per_share']) >= 0
            if not D(e['bonus_per_share']) and not D(e['transfer_per_share']):
                assert D(e['announced_net_cash_per_share']) == D(e['cash_per_share'])*D('.95')
                assert D(e['announced_short_supplement_per_old_share']) == D(e['cash_per_share'])*D('.15')
    fee = review['fee_rule'];assert sha(ROOT/fee['file']) == fee['sha256']
    primary_rules = json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())['rules']
    for r in review['supporting_rules']:
        assert r == next(old for old in primary_rules if old['name'] == r['name'])
        assert sha(ROOT/r['file']) == r['sha256']
    assert {r['name'] for r in review['supporting_rules']} == {'tax2012_sz','fee2015_qa'}
    tx = re.sub(r'\s+','',pymupdf.open(ROOT/fee['file'])[0].get_text())
    assert all(re.sub(r'\s+','',p['quote']) in tx for p in fee['proofs'])
    assert (fee['effective_date'],D(fee['sz_turnover_rate'])) == ('2012-09-01',D('.0000255'))
    discovery = json.loads((PUB/'rights_discovery.json').read_text())
    for e in review['rights_contracts']:
        item = next(x for x in discovery if x['symbol'] == e['symbol']);assert item['complete']
        rows = []
        for rec in item['receipts']:
            assert sha(ROOT/rec['file']) == rec['sha256'];rows.extend(json.loads((ROOT/rec['file']).read_text()).get('announcements') or [])
        total = json.loads((ROOT/item['receipts'][-1]['file']).read_text())['totalAnnouncement']
        assert len(rows) == len(item['rows']) == total and len({r['announcementId'] for r in rows}) == total
        source = e['listing_source'];assert sha(ROOT/source['file']) == source['sha256']
        p = e['listing_proof'];tx = re.sub(r'\s+','',pymupdf.open(ROOT/source['file'])[p['page']-1].get_text())
        assert p['quote'] in tx
        y,m,d = map(int,e['new_share_listing_date'].split('-'));assert f'{y}年{m}月{d}日' in p['quote']
        assert not e['account_subscription_receipt_verified'] and not e['account_allocation_verified']
    manifest = json.loads((PUB/'http_manifest.json').read_text());assert len(manifest) <= spec['collection']['maximum_requests']
    for r in manifest:
        if 'file' in r: assert sha(ROOT/'data_research/asr_v15/http'/r['file']) == r['sha256']
    assert sum(r.get('file','').endswith('.pdf') for r in manifest) <= spec['collection']['max_documents']
    contracts = json.loads((PUB/'contracts.json').read_text());cases = json.loads((PUB/'cash_cases.json').read_text());accounts = {};raw = {};checks = []
    terms = {(e['symbol'],e['ex_date']):e for e in review['terms']};rights = {(e['symbol'],e['ex_date']):e for e in review['rights_contracts']}
    def source_orders(account,ids):
        if account not in accounts:
            accounts[account] = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+suffix+'.csv'),dtype=str).fillna('') for suffix in ['batches','orders']]
        batches,orders = accounts[account];out = []
        for bid in ids:
            b = batches[batches.batch_id.map(lambda s:int(s)) == bid].iloc[0]
            rows = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1) == bid];rows = rows[rows.filled_qty.map(D) > 0]
            assert len(rows) == 2 and b.closed == 'True'
            buy = rows[rows.side == 'buy'].iloc[0];sell = rows[rows.side == 'sell'].iloc[0];q = D(buy.filled_qty)
            assert buy.date == b.entry_date < sell.date == b.exit_date and q == int(q) > 0 and q % 100 == 0
            for idx,r in rows.iterrows():
                assert r.status == 'filled' and D(r.requested_qty) == D(r.filled_qty);out.append((idx,r,int(q)))
        return sorted(out,key=lambda x:x[0])
    assert len(contracts) == 57 and {c['target_index'] for c in contracts} == set(range(57))
    for c in contracts:
        t = spec['targets'][c['target_index']];assert all(c[k] == v for k,v in t.items())
        source = source_orders(t['account'],[t['batch_id']]);q = source[0][2]
        assert c['original_quantity'] == q and c['original_order_rows'] == [o[0] for o in source] and not c['account_allocation_verified']
        key = (t['symbol'],t['ex_date'])
        if key in rights:
            e = rights[key];pairs = [(c['hypothetical_full_subscription'],e['subscription_ratio_per_old_share'])]
            assert c['kind'] == 'rights' and c['new_share_listing_date'] == e['new_share_listing_date']
            assert D(c['conditional_subscription_cash_cny']) == cents(q*D(e['subscription_ratio_per_old_share'])*D(e['subscription_price_cny']))
        elif D(terms[key]['bonus_per_share']) or D(terms[key]['transfer_per_share']):
            e = terms[key];pairs = [(c['bonus'],e['bonus_per_share']),(c['transfer'],e['transfer_per_share'])]
            assert c['kind'] == 'share_distribution' and c['new_share_listing_date'] == e['new_share_listing_date']
            if 'announced_initial_withholding_cny' in c:
                upfront = D(e['cash_per_share'])-D(e['announced_net_cash_per_share'])
                assert D(c['announced_initial_withholding_cny']) == cents(q*upfront)
                assert D(c['implied_taxable_base_per_old_share']) == upfront/D('.05')
                assert D(c['announced_short_supplement_cny']) == cents(q*D(e['announced_short_supplement_per_old_share']))
        else: assert c['kind'] == 'legacy_cash';continue
        assert c['status'] == 'CONTRACT_ONLY_BLOCKED' and c['qualified_model_win_rate'] is None
        for bound,ratio in pairs:
            exact = q*D(ratio);assert D(bound['theoretical_quantity']) == exact
            assert bound['lower_quantity'] == int(exact.to_integral_value(rounding=ROUND_FLOOR))
            assert bound['upper_quantity'] == int(exact.to_integral_value(rounding=ROUND_CEILING))
            assert bound['arithmetic_integer'] == (exact == int(exact)) and not bound['account_allocation_verified']
    calendar = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    raw_manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    cash_indices = {c['target_index'] for c in contracts if c['kind'] == 'legacy_cash'}
    for mode in ['isolated','cohort']:
        assert Counter(i for c in cases if c['mode'] == mode for i in c['target_indices']) == Counter(cash_indices)
    assert len({c['case_id'] for c in cases}) == len(cases)
    for c in cases:
        targets = [spec['targets'][i] for i in c['target_indices']];symbol = c['symbol'];account = c['account']
        assert all(t['account'] == account and t['symbol'] == symbol for t in targets)
        assert set(map(tuple,c['target_keys'])) == {(t['symbol'],t['ex_date']) for t in targets}
        expected_rows = source_orders(account,c['batch_ids']);assert len(expected_rows) == len(c['orders'])
        if c['mode'] == 'cohort':
            b = pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__batches.csv'))
            assert c['batch_ids'] == component_for(b[b.symbol == symbol],targets[0]['batch_id'],spec['evidence_cutoff'])
        else: assert c['batch_ids'] == [targets[0]['batch_id']] and len(targets) == 1
        for (idx,r,q),o in zip(expected_rows,c['orders']):
            assert (idx,r.date,r.symbol,r.side,q,int(D(r.batch_id))) == tuple(o[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            assert D(r.raw_price) == D(o['original_raw_price'])
        assert c['slippage_bps'] == next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
        if any(terms[(t['symbol'],t['ex_date'])]['tax_conflict'] for t in targets):
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'legacy_terms';continue
        if symbol.startswith('sh'):
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'historical_fee';continue
        assert c['status'] == 'PASS_LEGACY_CASH_SCENARIO_ONLY'
        end = max([o['date'] for o in c['orders']]+[e['pay_date'] for e in c['events']]);last = next(d for d in calendar if d >= end)
        assert c['sessions'] == [d for d in calendar if min(o['date'] for o in c['orders']) <= d <= last]
        entitlements = set()
        for e in catalog[catalog.symbol == symbol].itertuples():
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if (o['date'] <= e.record_date if pd.notna(e.record_date) else o['date'] < e.ex_date))
            if held: entitlements.add((symbol,e.ex_date))
        assert entitlements == {(e['symbol'],e['ex_date']) for e in c['events']}
        for e in c['events']:
            t = terms[(symbol,e['ex_date'])]
            for k in ['record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share','announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict']: assert e[k] == t[k]
            assert not t['tax_conflict'] and e['primary_sha256'] == t['source']['sha256'] and e['event_id'] == 'v15_'+symbol+'_'+e['ex_date']
        if symbol not in raw:
            item = next(r for r in raw_manifest['results'] if r['symbol'] == symbol);p = ROOT/'data_research/asr_v8'/item['bars']['file'];assert sha(p) == item['bars']['sha256']
            raw[symbol] = pd.read_parquet(p).set_index('date');raw[symbol].index = raw[symbol].index.strftime('%Y-%m-%d')
        checks.append(independent_cash(c,raw[symbol]))
    assert summary['cash_case_counts'] == {m:dict(Counter(c['status'] for c in cases if c['mode'] == m)) for m in ['isolated','cohort']}
    assert summary['isolated_cash_counts_by_model'] == {name:dict(Counter(c['status'] for c in cases if c['mode'] == 'isolated' and c['account'].split('__')[0] == name))
        for name in {c['account'].split('__')[0] for c in cases}}
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks)
    result = dict(name='asr',status='PASS_LEGACY_LOCAL_ACCOUNTING_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='07b07d9',independent_targets=57,events=19,legacy_cash_targets=27,share_contracts=21,rights_contracts=9,
        accepted_cash_cases=len(checks),rejected_cash_cases=len(cases)-len(checks),
        daily_snapshots=sum(c['snapshots'] for c in checks),receipts=sum(c['receipts'] for c in checks),arithmetic_error_cny='0.00',
        verified_visual_pages=pages,frozen_assets_and_inputs_checked=len(frozen),http_attempts=len(manifest),http_failures=sum(not r['ok'] for r in manifest),
        regression_tests=tests['tests_run'],complete_event_coverage=False,qualified_win_rate=None,new_market_backtest=False,model_retrained=False,
        original_overdue_batches_closed=0,live_trading_approved=False,jev_review='UNAVAILABLE_NO_MCP_TOOL',
        source_sha256={p:sha(ROOT/p) for p in ['asr_collect_legacy_v15.py','legacy_cash_v15.py','asr_legacy_v15.py','audit_asr_legacy_v15.py','test_legacy_v15.py','test_legacy_release_v15.py']},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [spec_path,review_path]+list(sorted(PUB.glob('*.json'))) if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
