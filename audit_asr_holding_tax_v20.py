"""Independent source, calendar, FIFO, Decimal and unchanged-control audit."""
import calendar
from collections import Counter
from datetime import date,datetime,timezone,timedelta
from decimal import Decimal,ROUND_HALF_UP
import json
import re
import subprocess

from bs4 import BeautifulSoup
import pandas as pd

from asr_reference_ingest import ROOT,dump,sha
from audit_asr_cash_v14 import component_for

D = Decimal
PUB = ROOT/'reports_v3/asr_v20'


def cents(value): return D(str(value)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def independent_rate(event,acquired,disposal,pending=False):
    a,b = date.fromisoformat(acquired),date.fromisoformat(disposal)
    assert b >= a
    year = a.year+(a.month == 12);month = a.month%12+1
    month_end = date(year,month,min(a.day,calendar.monthrange(year,month)[1]))
    legacy = event['record_date'] < '2015-09-08'
    assert event['record_date'] > '2013-01-01' and event['record_date'] != '2015-09-08'
    try: year_end = a.replace(year=a.year+1)
    except ValueError:
        year_end = date(a.year+1,2,28)
        if b == year_end+timedelta(days=1) and not pending: raise ValueError('Unverified leap-year counterpart')
        if b == year_end+timedelta(days=1): year_end = b
    tier = 'SHORT' if b <= month_end else 'MEDIUM' if b <= year_end else 'LONG'
    tax = {'SHORT':D('.20'),'MEDIUM':D('.10'),'LONG':D('.05') if legacy else D(0)}[tier]
    return tax-(D('.05') if legacy else D(0)),tier


def independent_trace(case,frame):
    symbol = case['symbol'];cash = D(case['initial_cash_cny']);physical = [];tax = [];claims = [];receipts = [];snapshots = [];decisions = []
    event = case['events'][0];legacy = event['record_date'] < '2015-09-08';current = None
    def emit(day,kind,amount=0,**fields): receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(amount)),**fields))
    def reserve():
        return sum((cents(c['remaining']*D(event['cash_per_share'])*independent_rate(event,tax[c['lot']][0],current,True)[0])+c['locked'] for c in claims if c['active']),D(0))
    for day in case['sessions']:
        current = day;before = sum(q for a,q in physical)
        for c in claims:
            if not c['active'] and day >= event['ex_date']:
                c['active'] = True;emit(day,'dividend_receivable',event_id=event['event_id'],gross=str(c['gross']))
        for o in case['orders']:
            if o['date'] != day: continue
            bar = frame.loc[day];q = o['quantity'];side = o['side']
            assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
            assert D(str(bar.raw_open)) == D(o['original_raw_price']) > 0
            p = D(str(bar.raw_open))*(1+D(case['slippage_bps'])*(1 if side == 'buy' else -1)/10000)
            n = cents(q*p);commission = cents(max(D(5),n*D('.0003')))
            if legacy:
                assert symbol.startswith('sz') and '2012-09-01' <= day < '2015-08-01'
                transfer = cents(n*D('.0000255'));stamp_rate = D('.001')
            else:
                assert '2015-08-01' <= day <= '2026-11-05'
                transfer = cents(n*(D('.00002') if day < '2022-04-29' else D('.00001')))
                stamp_rate = D('.001') if day < '2023-08-28' else D('.0005')
            fees = commission+transfer+(cents(n*stamp_rate) if side == 'sell' else D(0))
            if side == 'buy':
                delta = -cents(q*p+fees);assert q > 0 and q % 100 == 0 and -delta <= max(D(0),cash-reserve())
                physical.append([day,q])
            else:
                assert side == 'sell' and q > 0 and q <= sum(n for a,n in physical if a < day)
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
                    if not affected: continue
                    rate,tier = independent_rate(event,lot[0],day)
                    locked = cents(affected*D(event['cash_per_share'])*rate)
                    c['remaining'] -= affected;c['locked'] += locked
                    decisions.append(dict(event_id=event['event_id'],acquired=lot[0],disposal=day,quantity=affected,
                        tier=tier,supplement_rate=str(rate),tax_reserve_locked_cny=str(locked),actual_broker_debit=False))
                lot[1] -= take;left -= take
            assert left == 0
        assert sum(q for a,q in tax) == after
        if event['record_date'] == day:
            for i,(a,q) in enumerate(tax):
                if not q: continue
                gross = cents(q*D(event['cash_per_share']));upfront = cents(q*D(event['cash_per_share'])*D('.05')) if legacy else D(0)
                claims.append(dict(lot=i,remaining=q,gross=gross,upfront=upfront,locked=D(0),active=False,paid=False))
        if net: emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=net)
        for c in claims:
            if c['active'] and not c['paid'] and day >= event['pay_date']:
                amount = c['gross']-c['upfront'];cash += amount;c['paid'] = True
                fields = dict(event_id=event['event_id'],scheduled_date=event['pay_date'],credit_timing='conservative_session_close')
                if legacy: fields.update(gross=str(c['gross']),upfront_withholding=str(c['upfront']),withholding_is_scenario_not_account_receipt=True)
                emit(day,'cash_dividend',amount,**fields)
        stock = D(0)
        if after:
            assert frame.loc[day].source_row_valid == True
            mark = D(str(frame.loc[day].raw_close));assert mark > 0;stock = after*mark
        pending = sum((c['gross']-c['upfront'] for c in claims if c['active'] and not c['paid']),D(0));liability = reserve()
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-liability)),physical_shares={symbol:after},
            tax_shares={symbol:after},stock_value=str(cents(stock)),dividend_receivable=str(pending),dividend_tax_reserve=str(liability),
            locked_tax=str(sum((c['locked'] for c in claims),D(0))),nav_cny=str(cents(cash+stock+pending-liability)),
            upfront_withholding_scenario_cny=str(sum((c['upfront'] for c in claims if c['active']),D(0))),
            tax_reserve_is_upper_bound=any(c['active'] and c['remaining'] > 0 for c in claims)))
    assert receipts == case['receipts'],'Receipts differ'
    assert decisions == case['tax_disposals'],'Tax-lot decisions differ'
    assert len(snapshots) == len(case['snapshots'])
    for a,b in zip(snapshots,case['snapshots']):
        for k,v in a.items():
            if k in ['date','physical_shares','tax_shares','tax_reserve_is_upper_bound']: assert v == b[k],k
            else: assert D(v) == D(b[k]),(k,v,b[k])
    assert after == 0 and all(c['paid'] and c['remaining'] == 0 for c in claims)
    assert case['final_snapshot'] == case['snapshots'][-1]
    assert cents(D(snapshots[-1]['nav_cny'])-case['initial_cash_cny']) == D(case['economic_pnl_cny'])
    return dict(case_id=case['case_id'],account=case['account'],symbol=symbol,snapshots=len(snapshots),receipts=len(receipts),
        tax_disposals=len(decisions),gross_cash_cny=str(sum((c['gross'] for c in claims),D(0))),
        upfront_withholding_cny=str(sum((c['upfront'] for c in claims),D(0))),supplement_reserve_cny=str(reserve()),
        economic_pnl_cny=case['economic_pnl_cny'],arithmetic_error_cny='0.00')


def audit():
    spec_path = ROOT/'research/asr_v20_holding_tax.json';assert spec_path.read_bytes() == subprocess.check_output(['git','show','615a32d:research/asr_v20_holding_tax.json'],cwd=ROOT)
    spec = json.loads(spec_path.read_text())
    for p,h in spec['frozen_sha256'].items(): assert sha(ROOT/p) == h,p
    review_path = ROOT/'research/asr_v20_reviewed_tax.json';review = json.loads(review_path.read_text());summary = json.loads((PUB/'summary.json').read_text())
    assert sha(review_path) == summary['review_sha256']
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h,p
    assert len(review['rules']) == 6
    for rule in review['rules']:
        s = rule['source'];assert sha(ROOT/s['file']) == s['sha256']
        assert s['status_code'] == 200 and any(s['final_url'].startswith(u) for u in ['https://szs.mof.gov.cn/','https://www.mof.gov.cn/','https://shanghai.chinatax.gov.cn/'])
        tx = re.sub(r'\s+','',BeautifulSoup((ROOT/s['file']).read_bytes(),'html.parser').get_text(' ',strip=True))
        assert all(q in tx for q in rule['normalized_quotes'])
    supporting = review['csdc_daily_net_rule'];assert sha(ROOT/supporting['file']) == supporting['sha256']
    assert supporting == json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())['rules'][0]
    http = json.loads((PUB/'http_manifest.json').read_text());assert len(http) == summary['network_requests'] <= spec['collection']['maximum_requests']
    assert sum(r.get('file','').endswith('.pdf') for r in http) <= spec['collection']['max_documents']
    for r in http:
        if 'file' in r: assert sha(ROOT/r['file']) == r['sha256']
    r13 = json.loads((ROOT/'research/asr_v13_reviewed_actions.json').read_text());r15 = json.loads((ROOT/'research/asr_v15_reviewed_legacy.json').read_text());r19 = json.loads((ROOT/'research/asr_v19_reviewed_primary.json').read_text())
    keys14 = {(t['symbol'],t['ex_date']) for t in json.loads((ROOT/'research/asr_v14_cash_settlement.json').read_text())['targets']}
    keys15 = {(t['symbol'],t['ex_date']) for t in r15['terms'] if D(t['bonus_per_share']) == D(t['transfer_per_share']) == 0}
    keys19 = {(t['symbol'],t['ex_date']) for t in r19['events'] if D(t['event']['bonus_per_share']) == D(t['event']['transfer_per_share']) == 0}
    keys = keys14|keys15|keys19;assert len(keys) == 25
    sources = {(t['symbol'],t['ex_date']):t for t in r13['terms'] if (t['symbol'],t['ex_date']) in keys14}
    sources.update({(t['symbol'],t['ex_date']):t for t in r15['terms'] if (t['symbol'],t['ex_date']) in keys15})
    r19map = {(t['symbol'],t['ex_date']):t for t in r19['events']}
    events = {(t['symbol'],t['ex_date']):t for t in review['events']};assert set(events) == keys
    for k,r in events.items():
        e = r['event'];s = r['source'];assert sha(ROOT/s['file']) == s['sha256'] == e['primary_sha256']
        if k in keys19:
            assert e == r19map[k]['event'] and s == r19map[k]['source'];continue
        prior = sources[k];assert s == prior['source'] and e['primary_verified'] == prior['primary_terms_reviewed'] is True
        assert e['announcement_date'] == s['published_date']
        for f in ['symbol','record_date','ex_date','pay_date','cash_per_share','bonus_per_share','transfer_per_share']: assert e[f] == prior[f]
        if k in keys15:
            for f in ['announced_net_cash_per_share','announced_short_supplement_per_old_share','tax_conflict']: assert e[f] == prior[f]
    base = pd.read_csv(ROOT/'reports_v3/asr_v19/coverage.csv').fillna('');target_keys = {(r.account,r.batch_id,r.symbol,r.ex_date) for r in base.itertuples() if (r.symbol,r.ex_date) in keys}
    assert target_keys == {(t['account'],t['batch_id'],t['symbol'],t['ex_date']) for t in spec['targets']} and len(target_keys) == 82
    cases = json.loads((PUB/'cases.json').read_text());assert len(cases) == 82
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');calendar_days = pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.sort_values().tolist()
    accounts = {};bars = {};checks = [];rejections = [];controls = []
    old_cases = {}
    for p in ['reports_v3/asr_v14/cases.json','reports_v3/asr_v15/cash_cases.json','reports_v3/asr_v19/cases.json']:
        old_cases[p] = {c['case_id']:c for c in json.loads((ROOT/p).read_text())}
    indexed = base.set_index(['account','batch_id','symbol','ex_date'])
    for i,(t,c) in enumerate(zip(spec['targets'],cases)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i) and c['mode'] == 'cohort'
        account,symbol = t['account'],t['symbol'];e = events[(symbol,t['ex_date'])]['event'];assert c['events'] == [e]
        assert c['initial_cash_cny'] == 200000 and c['slippage_bps'] == next(r['slippage_bps'] for r in v11['runs'] if r['id'] == account)
        if account not in accounts: accounts[account] = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+s+'.csv'),dtype=str).fillna('') for s in ['batches','orders']]
        batches,orders = accounts[account];typed = batches.copy();typed['batch_id'] = typed.batch_id.map(int);typed['exit_date'] = typed.exit_date.replace('',float('nan'))
        ids = component_for(typed[typed.symbol.eq(symbol)],t['batch_id'],spec['evidence_cutoff']);assert sorted(c['batch_ids']) == ids
        expected = []
        for bid in ids:
            b = batches[batches.batch_id.eq(str(bid))].iloc[0];assert b.closed == 'True'
            rows = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1).eq(bid)&orders.filled_qty.map(D).gt(0)]
            assert len(rows) == 2 and set(rows.side) == {'buy','sell'}
            q = D(rows[rows.side.eq('buy')].iloc[0].filled_qty);assert q == int(q) > 0 and q % 100 == 0
            for idx,o in rows.iterrows():
                assert o.status == 'filled' and D(o.filled_qty) == D(o.requested_qty) and o.symbol == symbol
                assert o.date == (b.entry_date if o.side == 'buy' else b.exit_date);expected.append((idx,o,int(q)))
        expected.sort(key=lambda x:x[0]);assert len(expected) == len(c['orders'])
        for (idx,o,q),actual in zip(expected,c['orders']):
            assert (idx,o.date,o.symbol,o.side,q,int(D(o.batch_id))) == tuple(actual[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            assert D(o.raw_price) == D(actual['original_raw_price'])
        assert next(o['quantity'] for o in c['orders'] if o['side'] == 'buy' and o['batch_id'] == t['batch_id']) == t['original_quantity']
        conflict = e.get('tax_conflict',False)
        legacy = e['record_date'] < '2015-09-08'
        missing_terms = legacy and any(e.get(k) in [None,''] for k in ['announced_net_cash_per_share','announced_short_supplement_per_old_share'])
        if conflict or missing_terms or (legacy and symbol.startswith('sh')):
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'cash_terms'
            reason = 'Conflicting cash tax terms' if conflict else 'LEGACY_ANNOUNCED_WITHHOLDING_TERMS_UNVERIFIED' if missing_terms else 'SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED'
            assert c['reason'] == reason;rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=reason));continue
        assert c['status'] == 'PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY'
        expected_events = set()
        for ev in catalog[catalog.symbol.eq(symbol)].itertuples():
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if (o['date'] <= ev.record_date if pd.notna(ev.record_date) else o['date'] < ev.ex_date))
            if held: expected_events.add((symbol,ev.ex_date))
        assert expected_events == {(symbol,t['ex_date'])}
        start = min(o['date'] for o in c['orders']);end = max([o['date'] for o in c['orders']]+[e['pay_date']]);last = next(d for d in calendar_days if d >= end)
        assert c['sessions'] == [d for d in calendar_days if start <= d <= last]
        if symbol not in bars:
            item = next(x for x in manifest['results'] if x['symbol'] == symbol)
            bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');bars[symbol].index = bars[symbol].index.strftime('%Y-%m-%d')
        check = independent_trace(c,bars[symbol]);old_pnl = sum((D(o['original_notional'])*(1 if o['side'] == 'sell' else -1)-sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax']) for o in c['orders']),D(0))
        check.update(original_component_pnl_cny=str(old_pnl),difference_cny=str(D(c['economic_pnl_cny'])-old_pnl));checks.append(check)
        key = (account,t['batch_id'],symbol,t['ex_date']);prior = indexed.loc[key]
        if prior.state == 'LOCAL_SCENARIO_PASS':
            refs = json.loads(prior.current_refs_json);parsed = [ref.split('#') for ref in refs]
            previous = next(old_cases[path][cid] for path,cid in parsed if old_cases[path][cid]['mode'] == 'cohort')
            assert c['orders'] == previous['orders'] and c['receipts'] == previous['receipts'] and c['sessions'] == previous['sessions']
            assert D(c['economic_pnl_cny']) == D(previous['economic_pnl_cny'])
            fields = ['cash','available_cash','stock_value','dividend_receivable','dividend_tax_reserve','locked_tax','nav_cny']
            for a,b in zip(c['snapshots'],previous['snapshots']):
                assert a['date'] == b['date'] and a['physical_shares'] == b['physical_shares'] and a['tax_shares'] == b['tax_shares']
                assert all(D(a[k]) == D(b[k]) for k in fields)
            controls.append(dict(case_id=c['case_id'],prior_references=refs,amount_or_quantity_difference_cny='0.00',policy_metadata_updated=True))
    current = pd.read_csv(PUB/'coverage.csv').fillna('');assert list(current.columns) == list(base.columns) and len(current) == 2038
    keycols = ['account','batch_id','symbol','ex_date'];before = base.set_index(keycols);after = current.set_index(keycols)
    assert before.index.is_unique and after.index.is_unique and set(before.index) == set(after.index)
    case_map = {(c['account'],c['batch_id'],c['symbol'],c['ex_date']):c for c in cases}
    for k in before.index:
        a,b = before.loc[k],after.loc[k]
        if k not in case_map: assert a.equals(b);continue
        c = case_map[k];state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        for col in before.columns:
            if col not in ['state','history_json','current_refs_json','current_reasons_json']: assert a[col] == b[col]
        history = json.loads(b.history_json);assert history[:-1] == json.loads(a.history_json)
        h = dict(version=20,artifact='reports_v3/asr_v20/cases.json',case_id=c['case_id'],mode='cohort',state=state,original_status=c['status'],reason=c.get('reason',''))
        assert history[-1] == h and b.state == state
        assert json.loads(b.current_refs_json) == [h['artifact']+'#'+h['case_id']]
        assert json.loads(b.current_reasons_json) == ([c['reason']] if c['status'] == 'REJECTED' else [])
    states = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY','PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY']
    for s,g in [(summary['coverage'],current)]+[(summary['coverage_by_model'][m],g) for m,g in current.groupby('model')]:
        assert s == dict(associations=len(g),distinct_events=len(g[['symbol','ex_date']].drop_duplicates()),
            state_counts={state:int(g.state.eq(state).sum()) for state in states},passed_events=len(g[g.state.eq('LOCAL_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()),
            primary_date_associations=int(g.date_primary_verified.eq(True).sum()))
    assert summary['case_counts'] == dict(Counter(c['status'] for c in cases))
    assert summary['target_count'] == 82 and summary['event_count'] == 25 and summary['qualified_win_rate'] is None
    assert summary['source_history_references'] == sum(len(json.loads(h)) for h in current.history_json) == 314
    assert not summary['new_market_backtest'] and not summary['model_retrained'] and summary['original_overdue_batches_closed'] == 0
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks);dump(PUB/'rejection_checks.json',rejections);dump(PUB/'unchanged_controls.json',controls)
    sources = ['holding_tax_v20.py','asr_holding_tax_v20.py','audit_asr_holding_tax_v20.py','collect_asr_tax_v20.py','test_holding_tax_v20.py','test_holding_tax_release_v20.py']
    result = dict(name='asr',status='PASS_NATURAL_PERIOD_SCENARIOS_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),targets=82,events=25,
        passed_scenarios=len(checks),rejected_scenarios=len(rejections),unchanged_pass_controls=len(controls),
        independent_snapshots=sum(c['snapshots'] for c in checks),independent_receipts=sum(c['receipts'] for c in checks),
        independent_tax_disposals=sum(c['tax_disposals'] for c in checks),arithmetic_error_cny='0.00',
        coverage_rows_checked=2038,untouched_coverage_rows=1956,frozen_files=len(spec['frozen_sha256']),
        verified_rule_documents=6,regression_tests=tests['tests_run'],qualified_win_rate=None,network_requests=len(http),external_review='NOT_USED_USER_REQUEST',
        source_sha256={p:sha(ROOT/p) for p in sources},evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [spec_path,review_path]+sorted(PUB.glob('*.json'))+[PUB/'coverage.csv'] if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
