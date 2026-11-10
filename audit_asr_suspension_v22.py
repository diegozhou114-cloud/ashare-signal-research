"""Independent source, original-order, reference-mark and decimal-ledger audit."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import gzip
import json
import re
import subprocess

import pandas as pd
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_cash_v14 import component_for
from audit_asr_terms_v21 import check_source_event

D = Decimal
PUB = ROOT/'reports_v3/asr_v22'


def cents(x): return D(str(x)).quantize(D('.01'),rounding=ROUND_HALF_UP)


def independent_marks(case,frame,flags,interval,event,missing):
    """Rebuild from the last earlier observed row, not production carry logic."""
    rows = [];gaps = []
    for day in case['sessions']:
        if day in frame.index:
            bar = frame.loc[day]
            assert bar.source_row_valid == True and bar.is_suspended == False and D(str(bar.raw_close)) > 0
            assert flags[day]['tradestatus'] == '1' and not interval['start_date'] <= day < interval['resume_date']
            anchor = day;price = D(str(bar.raw_close));observed = str(price);actions = []
        else:
            assert interval['start_date'] <= day < interval['resume_date'] and flags[day]['tradestatus'] == '0'
            assert day in missing;gaps.append(day)
            earlier = frame[frame.index < day];assert not earlier.empty
            anchor = earlier.index[-1];bar = earlier.iloc[-1]
            assert bar.source_row_valid == True and bar.is_suspended == False and D(str(bar.raw_close)) > 0
            price = D(str(bar.raw_close));observed = None;actions = []
            if anchor < event['ex_date'] <= day:
                assert event['announcement_date'] <= event['ex_date']
                price = (price-D(event['cash_per_share']))/(D(1)+D(event['bonus_per_share'])+D(event['transfer_per_share']))
                actions.append(event['event_id'])
        rows.append(dict(date=day,observed_raw_close=observed,reference_price=str(price),is_theoretical=observed is None,
            reference_not_executable=True,fair_value_certified=False,official_historical_reference_verified=False,
            anchor_date=anchor,anchor_raw_close=str(D(str(frame.loc[anchor,'raw_close']))),applied_event_ids=actions,
            hypothetical_cent_tick_price=str(cents(price)),hypothetical_tick_minus_reference=str(cents(price)-price)))
    assert gaps == missing and rows == case['reference_schedule'],'Independent reference trace mismatch'
    return rows


def independent_ledger(case,frame,marks):
    """Unique original round trips; no production ledger, fees, tax or mark calls."""
    buy,sell = case['orders'];e = case['events'][0];symbol = case['symbol'];q = D(buy['quantity'])
    transfer = D(e['transfer_per_share']);added = q*transfer
    assert q == int(q) > 0 and q % 100 == 0 and D(sell['quantity']) == q
    assert buy['date'] <= e['record_date'] < e['ex_date'] < sell['date'] and D(e['bonus_per_share']) == 0
    assert (pd.Timestamp(sell['date'])-pd.Timestamp(buy['date'])).days <= 28
    assert D(e['announced_net_cash_per_share']) == D(e['cash_per_share'])*D('.95')
    assert D(e['announced_short_supplement_per_old_share']) == D(e['cash_per_share'])*D('.15')
    assert symbol.startswith('sz') and added == int(added)
    if added: assert e['ex_date'] == e['credit_date'] == e['first_trading_date']
    expected_orders = [buy,dict(sell,quantity=int(q+added))]
    assert case['execution_orders'] == expected_orders
    assert case['ledger_kind'] == ('legacy_transfer' if added else 'natural_period_cash')
    gross = cents(q*D(e['cash_per_share']));upfront = cents(gross*D('.05'));tax = cents(gross*D('.15'))
    cash = D(case['initial_cash_cny']);held = 0;active = paid = False;locked = D(0);receipts = [];snapshots = []
    event_id = 'v17_cash_component_'+symbol if added else e['event_id']
    def emit(day,kind,amount=0,**fields): receipts.append(dict(date=day,kind=kind,cash_delta=str(cents(amount)),**fields))
    for day,mark in zip(case['sessions'],marks):
        if day == e['ex_date']:
            active = True;emit(day,'dividend_receivable',event_id=event_id,gross=str(gross))
        for o in expected_orders:
            if o['date'] != day: continue
            b = frame.loc[day];assert b.source_row_valid == True and b.is_suspended == False and b.is_st == False
            assert D(str(b.raw_open)) == D(o['original_raw_price']) > 0 and '2012-09-01' <= day < '2015-08-01'
            price = D(str(b.raw_open))*(D(1)+(D(1) if o['side'] == 'buy' else D(-1))*D(case['slippage_bps'])/10000)
            n = cents(D(o['quantity'])*price)
            fees = cents(max(D(5),n*D('.0003')))+cents(n*D('.0000255'))
            if o['side'] == 'buy':
                delta = -cents(D(o['quantity'])*price+fees);assert -delta <= cash;held = int(q)
            else:
                assert held == int(q+added) and day > buy['date']
                if added: assert day > e['credit_date']
                fees += cents(n*D('.001'));delta = cents(D(o['quantity'])*price-fees);held = 0;locked = tax
            cash += delta;emit(day,o['side'],delta,symbol=symbol,quantity=o['quantity'],price=str(price),fees=str(fees))
            emit(day,'daily_net_tax_position',symbol=symbol,net_quantity=int(q) if o['side'] == 'buy' else -int(q+added))
        if active and not paid and day >= e['pay_date']:
            cash += gross-upfront;paid = True
            emit(day,'cash_dividend',gross-upfront,event_id=event_id,gross=str(gross),upfront_withholding=str(upfront),
                scheduled_date=e['pay_date'],credit_timing='conservative_session_close',withholding_is_scenario_not_account_receipt=True)
        if added and day == e['credit_date']:
            assert held == q;held += int(added)
            emit(day,'announced_transfer_close',symbol=symbol,quantity=int(added),allocation_is_scenario=True,
                new_share_tax_age_certified=False,account_receipt_verified=False)
        stock = D(held)*D(mark['reference_price']);pending = gross-upfront if active and not paid else D(0)
        reserve = tax if active else D(0);nav = cents(cash+stock+pending-reserve)
        unknown = bool(held and mark['is_theoretical'])
        snapshots.append(dict(date=day,cash=str(cash),available_cash=str(max(D(0),cash-reserve)),
            physical_shares={symbol:held},tax_shares={symbol:held},locked_tax=str(locked),
            stock_value=None if unknown else str(cents(stock)),nav_cny=None if unknown else str(nav),
            reference_stock_value_cny=str(cents(stock)),reference_nav_cny=str(nav),dividend_receivable=str(pending),
            dividend_tax_reserve=str(reserve),upfront_withholding_scenario_cny=str(upfront if active else D(0)),
            theoretical_held_mark=unknown,reference_mark=mark,reference_mark_enables_execution=False,
            reference_mark_in_available_cash=False,fair_value_certified=False,real_brokerage_reconciliation=False))
    assert paid and held == 0 and receipts == case['receipts'],'Independent cash/share/tax receipt mismatch'
    assert len(snapshots) == len(case['snapshots'])
    for a,b in zip(snapshots,case['snapshots']):
        for k,v in a.items():
            if k in ['date','physical_shares','tax_shares','reference_mark'] or v is None or isinstance(v,bool): assert b[k] == v,(k,b[k],v)
            else: assert D(b[k]) == D(v),(k,b[k],v)
    assert case['final_snapshot'] == case['snapshots'][-1]
    assert D(case['conditional_economic_pnl_cny']) == cents(cash-tax-D(case['initial_cash_cny']))
    assert case['transferred_quantity'] == int(added) and case['original_entitled_quantity'] == q
    assert not case['new_share_tax_age_certified'] and not case['new_share_tax_age_used_for_dividend'] and not case['account_allocation_verified']
    expected_tax = [] if added else [dict(event_id=e['event_id'],acquired=buy['date'],disposal=sell['date'],quantity=int(q),
        tier='SHORT',supplement_rate='0.15',tax_reserve_locked_cny=str(tax),actual_broker_debit=False)]
    assert case['tax_disposals'] == expected_tax
    old_pnl = sum((D(o['original_notional'])*(1 if o['side'] == 'sell' else -1)-
        sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax']) for o in case['orders']),D(0))
    return dict(case_id=case['case_id'],account=case['account'],symbol=symbol,original_quantity=int(q),transferred_quantity=int(added),
        full_exit_quantity=int(q+added),full_exit_is_odd_lot=bool((q+added)%100),gross_cash_cny=str(gross),
        upfront_withholding_cny=str(upfront),supplement_reserve_cny=str(tax),conditional_economic_pnl_cny=case['conditional_economic_pnl_cny'],
        original_synthetic_component_pnl_cny=str(old_pnl),difference_cny=str(cents(D(case['conditional_economic_pnl_cny'])-old_pnl)),
        snapshots=len(snapshots),receipts=len(receipts),missing_observed_nav=sum(s['nav_cny'] is None for s in snapshots),arithmetic_error_cny='0.00')


def audit():
    sp = ROOT/'research/asr_v22_suspension_marks.json';schema_path = ROOT/'research/asr_v22_reference_schema.json'
    assert sp.read_bytes() == subprocess.check_output(['git','show','755368a:research/asr_v22_suspension_marks.json'],cwd=ROOT)
    assert schema_path.read_bytes() == subprocess.check_output(['git','show','38e36f8:research/asr_v22_reference_schema.json'],cwd=ROOT)
    spec = json.loads(sp.read_text());schema = json.loads(schema_path.read_text())
    for paths in [spec['frozen_sha256'],schema['evidence_sha256']]:
        for p,h in paths.items(): assert sha(ROOT/p) == h,p
    review_path = ROOT/'research/asr_v22_reviewed_suspension.json';review = json.loads(review_path.read_text())
    summary = json.loads((PUB/'summary.json').read_text());assert sha(review_path) == summary['review_sha256']
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h,p
    http = json.loads((PUB/'http_manifest.json').read_text());assert len(http) == summary['network_requests'] <= spec['collection']['maximum_requests']
    for r in http:
        if 'file' in r: assert sha(ROOT/r['file']) == r['sha256'] and (ROOT/r['file']).stat().st_size == r['bytes']
    assert len(list((ROOT/'data_research/asr_v22/http').glob('*.pdf'))) <= spec['collection']['max_documents']
    texts = {};quotes = 0
    assert len(review['documents']) == 14 and Counter(d['kind'] for d in review['documents']) == {'issuer':10,'rule':4}
    for doc in review['documents']:
        s = doc['source'];assert sha(ROOT/s['file']) == s['sha256'] and sha(ROOT/s['text_file']) == s['text_sha256']
        pages = [re.sub(r'\s+','',p.extract_text() or '') for p in PdfReader(ROOT/s['file']).pages]
        assert len(pages) == doc['pages']
        for p in doc['proofs']: assert p['quote'] in pages[p['page']-1];quotes += 1
        texts[s['announcement_id']] = ''.join(pages)
    visuals = review['visual_pages'];assert len(visuals) == 23
    assert {(v['announcement_id'],v['page']) for v in visuals} == {(d['source']['announcement_id'],p['page']) for d in review['documents'] for p in d['proofs']}
    for v in visuals: assert sha(ROOT/v['file']) == v['sha256'] and v['visually_reviewed'] is True
    formula = '除权（息)参考价＝〔（前收盘价-现金红利）+配股价格×股份变动比例〕÷（1+股份变动比例）'
    assert all(formula in texts[i] for i in ['605309','605304'])
    assert '自2013年8月5日起施行' in texts['605309'] and '本决定自发布之日起施行' in texts['605304']
    assert '第3.1.4条修改为' in texts['605274'] and '本通知自2015年1月19日起正式施行' in texts['605274']
    assert review['reference_formula']['sh_historical_applicability_verified'] is False
    intervals = {i['symbol']:i for i in review['intervals']};assert set(intervals) == set(spec['missing_holding_dates']) and len(intervals) == 3
    def source_day(text,pattern):
        m = re.search(pattern,text);assert m,pattern
        return '%04d-%02d-%02d'%tuple(map(int,m.groups()))
    for i in intervals.values():
        start = source_day(texts[i['start_source']],r'自(\d{4})年(\d{1,2})月(\d{1,2})日(?:开市起|起)(?:连续)?停牌')
        resume = source_day(texts[i['resume_source']],r'于(\d{4})年(\d{1,2})月(\d{1,2})日开市起复牌')
        assert (start,resume) == (i['start_date'],i['resume_date'])
    terms = json.loads((ROOT/'research/asr_v21_reviewed_terms.json').read_text());events = {(e['symbol'],e['ex_date']):e['event'] for e in terms['events']}
    for e in terms['events']:
        check_source_event(e,''.join(re.sub(r'\s+','',p.extract_text() or '') for p in PdfReader(ROOT/e['source']['file']).pages))
    cases = json.loads((PUB/'cases.json').read_text());old = json.loads((ROOT/'reports_v3/asr_v21/cases.json').read_text());assert len(cases) == len(old) == len(spec['targets']) == 9
    calendar = sorted(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());accounts = {};frames = {};flags = {};checks = [];rejections = [];mark_checks = []
    for i,(t,c,prior) in enumerate(zip(spec['targets'],cases,old)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i)
        assert c['prior_v21_refusal'] == {k:prior[k] for k in ['status','rejection_stage','reason']}
        assert c['orders'] == prior['orders'] and c['sessions'] == prior['sessions'] and c['batch_ids'] == prior['batch_ids']
        assert c['initial_cash_cny'] == 200000 and c['slippage_bps'] == prior['slippage_bps'] and c['mode'] == 'cohort'
        account,symbol = t['account'],t['symbol'];event = events[(symbol,t['ex_date'])];assert c['events'] == [event]
        if account not in accounts:
            accounts[account] = [pd.read_csv(ROOT/'data_research/asr_v11'/(account+'__'+s+'.csv'),dtype=str).fillna('') for s in ['batches','orders']]
        batches,orders = accounts[account];typed = batches.copy();typed['batch_id'] = typed.batch_id.map(int);typed['exit_date'] = typed.exit_date.replace('',float('nan'))
        assert c['batch_ids'] == component_for(typed[typed.symbol.eq(symbol)],t['batch_id'],spec['evidence_cutoff']) == [t['batch_id']]
        b = batches[batches.batch_id.eq(str(t['batch_id']))].iloc[0];assert b.closed == 'True' and b.entry_date == t['entry_date'] and b.exit_date == t['exit_date']
        os = orders[orders.batch_id.map(lambda x:int(D(x)) if x else -1).eq(t['batch_id'])&orders.filled_qty.map(D).gt(0)]
        assert len(os) == len(c['orders']) == 2 and list(os.side) == ['buy','sell']
        for (idx,o),actual in zip(os.iterrows(),c['orders']):
            assert o.status == 'filled' and D(o.filled_qty) == D(o.requested_qty) and o.symbol == symbol
            assert (idx,o.date,o.symbol,o.side,t['original_quantity'],t['batch_id']) == tuple(actual[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            for f,k in [('filled_qty','original_filled_qty'),('requested_qty','original_requested_qty'),('raw_price','original_raw_price'),('execution_price','original_execution_price'),('notional','original_notional'),('commission','original_commission'),('transfer_fee','original_transfer_fee'),('stamp_tax','original_stamp_tax')]:
                assert abs(D(o[f])-D(actual[k])) <= D('.000000001')
        assert D(os[os.side.eq('buy')].iloc[0].filled_qty) == t['original_quantity']
        entitlements = set()
        for ev in catalog[catalog.symbol.eq(symbol)].itertuples():
            position = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if (o['date'] <= ev.record_date if pd.notna(ev.record_date) else o['date'] < ev.ex_date))
            if position: entitlements.add(ev.ex_date)
        assert entitlements == {t['ex_date']}
        last = next(d for d in calendar if d >= max(t['exit_date'],event['pay_date']))
        assert c['sessions'] == [d for d in calendar if t['entry_date'] <= d <= last]
        if symbol not in frames:
            item = next(x for x in manifest['results'] if x['symbol'] == symbol)
            for s in [item['bars']]+item['receipts']: assert sha(ROOT/'data_research/asr_v8'/s['file']) == s['sha256']
            frames[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');frames[symbol].index = frames[symbol].index.strftime('%Y-%m-%d')
            receipt = next(x for x in item['receipts'] if x['file'].endswith('/status.json.gz'))
            raw = json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()));assert raw['error_code'] == '0' and raw['symbol'] == symbol
            records = [dict(zip(raw['fields'],x)) for x in raw['rows']];flags[symbol] = {r['date']:r for r in records};assert len(records) == len(flags[symbol])
        frame = frames[symbol];interval = intervals[symbol];missing = spec['missing_holding_dates'][symbol]
        assert missing == [d for d in calendar if interval['start_date'] <= d < interval['resume_date']] and len(missing) == interval['missing_session_count']
        for o in c['orders']:
            bar = frame.loc[o['date']];assert bar.source_row_valid == True and bar.is_suspended == False and bar.is_st == False
            assert flags[symbol][o['date']]['tradestatus'] == '1' and D(str(bar.raw_open)) == D(o['original_raw_price']) > 0
        marks = independent_marks(c,frame,flags[symbol],interval,event,missing)
        mark_checks.append(dict(case_id=c['case_id'],account=account,symbol=symbol,missing_dates=missing,reference_rows=len(marks),
            provider_suspension_observations=len(missing),official_historical_reference_verified=False,fair_value_certified=False))
        if symbol == 'sh601599':
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'action_scope' and c['reason'] == 'MODERN_TRANSFER_CREDIT_AND_NEW_SHARE_TAX_UNVERIFIED'
            assert event['credit_date'] is None and event['first_trading_date'] == '2016-06-13'
            assert not any(k in c for k in ['snapshots','receipts','execution_orders','economic_pnl_cny','conditional_economic_pnl_cny'])
            rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=c['reason'],reference_price_only=True));continue
        assert c['status'] == 'PASS_REFERENCE_MARK_SETTLEMENT_SCENARIO_ONLY';checks.append(independent_ledger(c,frame,marks))
    base = pd.read_csv(ROOT/'reports_v3/asr_v21/coverage.csv').fillna('');coverage = pd.read_csv(PUB/'coverage.csv').fillna('');keys = ['account','batch_id','symbol','ex_date']
    assert list(base.columns) == list(coverage.columns) and len(base) == len(coverage) == 2038
    before = base.set_index(keys);after = coverage.set_index(keys);assert before.index.is_unique and after.index.is_unique and list(before.index) == list(after.index)
    case_map = {tuple(c[k] for k in keys):c for c in cases};assert len(case_map) == 9
    for key in before.index:
        a,b = before.loc[key],after.loc[key]
        if key not in case_map: assert a.equals(b);continue
        c = case_map[key];state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_REFERENCE_SCENARIO_PASS'
        assert a.state == 'EXPLICIT_REJECTION'
        for col in before.columns:
            if col not in ['state','history_json','current_refs_json','current_reasons_json']: assert a[col] == b[col]
        h = dict(version=22,artifact='reports_v3/asr_v22/cases.json',case_id=c['case_id'],mode='cohort',state=state,original_status=c['status'],reason=c.get('reason',''))
        assert json.loads(b.history_json) == json.loads(a.history_json)+[h] and b.state == state
        assert json.loads(b.current_refs_json) == [h['artifact']+'#'+h['case_id']]
        assert json.loads(b.current_reasons_json) == ([c['reason']] if c['status'] == 'REJECTED' else [])
    states = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY','PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY','LOCAL_REFERENCE_SCENARIO_PASS']
    for expected,g in [(summary['coverage'],coverage)]+[(summary['coverage_by_model'][m],g) for m,g in coverage.groupby('model')]:
        assert expected == dict(associations=len(g),distinct_events=len(g[['symbol','ex_date']].drop_duplicates()),state_counts={s:int(g.state.eq(s).sum()) for s in states},
            passed_events=len(g[g.state.eq('LOCAL_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()),primary_date_associations=int(g.date_primary_verified.eq(True).sum()),
            reference_passed_events=len(g[g.state.eq('LOCAL_REFERENCE_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()))
        assert sum(expected['state_counts'].values()) == len(g)
    assert summary['case_counts'] == dict(Counter(c['status'] for c in cases)) and len(checks) == 6 and len(rejections) == 3
    assert summary['rejection_reasons'] == dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED'))
    assert summary['source_history_references'] == sum(len(json.loads(h)) for h in coverage.history_json) == 332
    assert summary['unique_reference_gap_dates'] == len({(c['symbol'],d) for c in mark_checks for d in c['missing_dates']}) == 72
    assert summary['missing_observed_nav_snapshots'] == sum(c['missing_observed_nav'] for c in checks) == 39
    assert summary['qualified_win_rate'] is None and not summary['win_rate_improvement_proven'] and not summary['model_retrained'] and not summary['new_market_backtest']
    assert summary['status'] == 'PAPER_ONLY_BLOCKED' and not summary['strict_pit_complete'] and not summary['complete_event_coverage'] and summary['original_overdue_batches_closed'] == 0
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks);dump(PUB/'rejection_checks.json',rejections);dump(PUB/'reference_checks.json',mark_checks)
    sources = ['asr_suspension_v22.py','asr_collect_suspension_v22.py','audit_asr_suspension_v22.py','test_suspension_v22.py','test_suspension_release_v22.py']
    result = dict(name='asr',status='PASS_REFERENCE_SCENARIO_AUDIT_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        targets=9,events=3,accepted_reference_scenarios=6,reference_market_events=2,rejected_scenarios=3,
        independent_snapshots=sum(c['snapshots'] for c in checks),independent_receipts=sum(c['receipts'] for c in checks),
        arithmetic_verification_performed=True,arithmetic_error_cny='0.00',coverage_rows_checked=2038,untouched_coverage_rows=2029,
        frozen_files=len(spec['frozen_sha256']),additional_frozen_evidence=len(schema['evidence_sha256']),reviewed_documents=14,
        verified_quotes=quotes,visual_pages=23,regression_tests=tests['tests_run'],qualified_win_rate=None,
        unique_missing_security_dates=72,provider_suspension_observations=sum(len(c['missing_dates']) for c in mark_checks),
        reference_rows_checked=sum(c['reference_rows'] for c in mark_checks),missing_observed_nav_snapshots=39,
        network_requests=len(http),audit_network_requests=0,external_review='NOT_USED_USER_REQUEST',source_sha256={p:sha(ROOT/p) for p in sources},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [sp,schema_path,review_path]+sorted(PUB.glob('*.json'))+[PUB/'coverage.csv'] if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
