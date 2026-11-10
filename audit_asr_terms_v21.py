"""Source-derived contract checks and independent existing-ledger arithmetic."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import re
import subprocess

import pandas as pd
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha
from audit_asr_cash_v14 import component_for
from audit_asr_holding_tax_v20 import independent_trace
from audit_asr_share_expansion_v17 import independent_transfer

D = Decimal
PUB = ROOT/'reports_v3/asr_v21'


def source_fields(symbol,text):
    """Parse the reviewed issuers' literal units and labelled dates independently."""
    text = re.sub(r'\s+','',text)
    def amount(pattern):
        found = re.search(pattern,text);assert found,pattern
        return D(found[1])
    def day(label):
        found = re.search(label+r'(\d{4})年(\d{1,2})月(\d{1,2})日',text);assert found,label
        return '%04d-%02d-%02d'%tuple(map(int,found.groups()))
    fields = dict(record_date=day(r'(?:权益|股权)登记日(?:为)?：'),ex_date=day('除权除息日(?:为)?：'),bonus_per_share=D(0))
    assert not re.search(r'每10股(?:送|派送)\d',text),'Unexpected bonus shares'
    if symbol.startswith('sz'):
        fields.update(cash_per_share=amount(r'向全体股东每10股派([\d.]+)元人民币现金')/10,
            announced_net_cash_per_share=amount(r'先按每10股派([\d.]+)元')/10,
            announced_short_supplement_per_old_share=amount(r'每10股补缴税款([\d.]+)元')/10,
            pay_date=day('现金红利将于'))
        ratio = re.search(r'每10股转增([\d.]+)股',text)
        fields['transfer_per_share'] = D(ratio[1])/10 if ratio else D(0)
        if ratio:
            fields.update(credit_date=day(r'本次所送（转）股于'),first_trading_date=day('无限售流通股的起始交易日为'))
    else:
        fields.update(cash_per_share=amount(r'每股派发现金红利：人民币([\d.]+)元'),
            transfer_per_share=amount(r'每股转增股本：([\d.]+)股'),pay_date=day('现金红利发放日：'),
            first_trading_date=day('新增无限售条件流通股份上市日：'),credit_date=None)
        assert '公司本次资本公积金转增股本不扣税' in text
        assert not re.search(r'\d{4}年\d+月\d+日[^。]{0,8}直接计入股东账户',text)
    return fields


def check_source_event(item,text):
    e = item['event'];expected = source_fields(item['symbol'],text)
    for k,v in expected.items():
        assert (D(e[k]) == v if isinstance(v,D) else e[k] == v),(k,e.get(k),v)
    assert e['symbol'] == item['symbol'] and e['ex_date'] == item['ex_date']
    assert e['primary_verified'] is True and e['primary_sha256'] == item['source']['sha256']
    assert e['announcement_date'] == item['source']['published_date'] and e['tax_conflict'] is False


def check_gap_rejection(case,frame):
    missing = [day for day in case['sessions'] if day not in frame.index and
        sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in case['orders'] if o['date'] <= day) > 0]
    if not missing: return []
    assert case['status'] == 'REJECTED' and case['rejection_stage'] == 'raw_bars'
    assert case['reason'] == 'Missing exact holding mark: '+missing[0]
    assert not any(k in case for k in ['economic_pnl_cny','snapshots','receipts','execution_orders'])
    return missing


def audit():
    spec_path = ROOT/'research/asr_v21_asr_terms.json'
    assert spec_path.read_bytes() == subprocess.check_output(['git','show','95dee79:research/asr_v21_asr_terms.json'],cwd=ROOT)
    spec = json.loads(spec_path.read_text())
    for p,h in spec['frozen_sha256'].items(): assert sha(ROOT/p) == h,p
    review_path = ROOT/'research/asr_v21_reviewed_terms.json';review = json.loads(review_path.read_text())
    summary = json.loads((PUB/'summary.json').read_text());assert sha(review_path) == summary['review_sha256']
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h,p
    texts = {};quotes = 0
    assert len(review['documents']) == len(spec['sources']) == 5
    assert {d['source']['announcement_id'] for d in review['documents']} == {s['announcement_id'] for s in spec['sources']}
    for doc in review['documents']:
        s = doc['source'];assert s in spec['sources'] and sha(ROOT/s['file']) == s['sha256']
        pages = [re.sub(r'\s+','',p.extract_text() or '') for p in PdfReader(ROOT/s['file']).pages];assert len(pages) == doc['pages']
        for p in doc['proofs']: assert p['quote'] in pages[p['page']-1];quotes += 1
        texts[s['announcement_id']] = ''.join(pages)
    assert len(review['visual_pages']) == 13
    assert {(v['announcement_id'],v['page']) for v in review['visual_pages']} == {(d['source']['announcement_id'],i+1) for d in review['documents'] for i in range(d['pages'])}
    for v in review['visual_pages']: assert sha(ROOT/v['file']) == v['sha256'] and v['visually_reviewed'] is True
    events = {(r['symbol'],r['ex_date']):r for r in review['events']};assert len(events) == len(review['events']) == 3
    for r in events.values(): check_source_event(r,texts[r['source']['announcement_id']])
    chain = review['correction'];assert [chain[k] for k in ['prior','withdrawal','replacement']] == ['1200831188','1200870751','1200889742']
    old = source_fields('sz002665',texts[chain['prior']]);new = source_fields('sz002665',texts[chain['replacement']])
    assert [old['record_date'],old['ex_date']] == ['2015-04-20','2015-04-21']
    assert [new['record_date'],new['ex_date']] == ['2015-04-29','2015-04-30']
    assert '更改后的实施日期详见随后另行公告更新版' in texts[chain['withdrawal']]
    base = pd.read_csv(ROOT/'reports_v3/asr_v20/coverage.csv').fillna('');keycols = ['account','batch_id','symbol','ex_date']
    target_keys = {tuple(t[k] for k in keycols) for t in spec['targets']}
    only_asr = base[base.model.eq('asr')&base.state.eq('PRIMARY_DATES_ONLY')]
    assert set(only_asr[keycols].itertuples(index=False,name=None)) == target_keys
    all_same_events = base[[(r.symbol,r.ex_date) in events for r in base.itertuples()]]
    assert set(all_same_events[keycols].itertuples(index=False,name=None)) == target_keys and len(target_keys) == 9
    cases = json.loads((PUB/'cases.json').read_text());assert len(cases) == 9
    manifest = json.loads((ROOT/'data_research/asr_v8/manifest.json').read_text());v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv');calendar = sorted(pd.read_csv(ROOT/'data_research/time_extension_v4/bars/sh000300.csv').date.tolist())
    accounts = {};bars = {};status_rows = {};inputs = {};checks = [];rejections = []
    for i,(t,c) in enumerate(zip(spec['targets'],cases)):
        assert all(c[k] == v for k,v in t.items()) and c['case_id'] == 'target_'+str(i) and c['mode'] == 'cohort'
        account,symbol = t['account'],t['symbol'];e = events[(symbol,t['ex_date'])]['event'];assert c['events'] == [e]
        assert c['initial_cash_cny'] == 200000 and c['slippage_bps'] == next(x['slippage_bps'] for x in v11['runs'] if x['id'] == account)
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
        for (idx,o,q),a in zip(expected,c['orders']):
            assert (idx,o.date,o.symbol,o.side,q,int(D(o.batch_id))) == tuple(a[k] for k in ['source_order_row','date','symbol','side','quantity','batch_id'])
            for f,k in [('filled_qty','original_filled_qty'),('requested_qty','original_requested_qty'),('raw_price','original_raw_price'),('execution_price','original_execution_price'),('notional','original_notional'),('commission','original_commission'),('transfer_fee','original_transfer_fee'),('stamp_tax','original_stamp_tax')]:
                assert abs(D(o[f])-D(a[k])) <= D('.000000001')
        assert next(o['quantity'] for o in c['orders'] if o['side'] == 'buy' and o['batch_id'] == t['batch_id']) == t['original_quantity']
        selected = set()
        for ev in catalog[catalog.symbol.eq(symbol)].itertuples():
            held = sum(o['quantity']*(1 if o['side'] == 'buy' else -1) for o in c['orders'] if (o['date'] <= ev.record_date if pd.notna(ev.record_date) else o['date'] < ev.ex_date))
            if held: selected.add((symbol,ev.ex_date))
        assert selected == {(symbol,t['ex_date'])}
        start = min(o['date'] for o in c['orders']);end = max([o['date'] for o in c['orders']]+[e['pay_date']]);last = next(d for d in calendar if d >= end)
        assert c['sessions'] == [d for d in calendar if start <= d <= last]
        if symbol not in bars:
            item = next(x for x in manifest['results'] if x['symbol'] == symbol)
            for s in [item['bars']]+item['receipts']:
                p = ROOT/'data_research/asr_v8'/s['file'];assert sha(p) == s['sha256'];inputs[str(p.relative_to(ROOT))] = s['sha256']
            bars[symbol] = pd.read_parquet(ROOT/'data_research/asr_v8'/item['bars']['file']).set_index('date');bars[symbol].index = bars[symbol].index.strftime('%Y-%m-%d')
            receipt = next(s for s in item['receipts'] if s['file'].endswith('/status.json.gz'))
            status = json.loads(gzip.decompress((ROOT/'data_research/asr_v8'/receipt['file']).read_bytes()))
            assert status['error_code'] == '0' and status['symbol'] == symbol
            records = [dict(zip(status['fields'],row)) for row in status['rows']]
            assert len({r['date'] for r in records}) == len(records)
            status_rows[symbol] = {r['date']:r for r in records}
        for o in c['orders']:
            row = bars[symbol].loc[o['date']]
            assert row.source_row_valid == True and row.is_suspended == False and row.is_st == False
            assert D(str(row.raw_open)) == D(o['original_raw_price']) > 0
        missing = check_gap_rejection(c,bars[symbol])
        if missing:
            flags = [dict(date=day,tradestatus=status_rows[symbol].get(day,{}).get('tradestatus'),
                isST=status_rows[symbol].get(day,{}).get('isST')) for day in missing]
            rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=c['reason'],
                missing_holding_dates=missing,provider_status=flags,official_suspension_primary_verified=False,no_mark_imputation=True));continue
        if symbol == 'sh601599':
            assert e['credit_date'] is None and e['first_trading_date'] == '2016-06-13'
            assert c['status'] == 'REJECTED' and c['rejection_stage'] == 'ledger_replay' and c['reason'] == 'Outside registered old cash/transfer type'
            assert 'economic_pnl_cny' not in c and 'snapshots' not in c
            rejections.append(dict(case_id=c['case_id'],account=account,symbol=symbol,reason=c['reason']));continue
        if D(e['transfer_per_share']):
            assert c['status'] == 'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY'
            check = independent_transfer(dict(c,event=e,original_orders=c['orders']),bars[symbol])
        else:
            assert c['status'] == 'PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY';check = independent_trace(c,bars[symbol])
        old_pnl = sum((D(o['original_notional'])*(1 if o['side'] == 'sell' else -1)-sum(D(o[k]) for k in ['original_commission','original_transfer_fee','original_stamp_tax']) for o in c['orders']),D(0))
        check.update(original_component_pnl_cny=str(old_pnl),difference_cny=str(D(c['economic_pnl_cny'])-old_pnl));checks.append(check)
    current = pd.read_csv(PUB/'coverage.csv').fillna('');assert list(current.columns) == list(base.columns) and len(current) == 2038
    before = base.set_index(keycols);after = current.set_index(keycols);assert before.index.is_unique and after.index.is_unique and set(before.index) == set(after.index)
    case_map = {(c['account'],c['batch_id'],c['symbol'],c['ex_date']):c for c in cases}
    for key in before.index:
        a,b = before.loc[key],after.loc[key]
        if key not in case_map: assert a.equals(b);continue
        c = case_map[key];state = 'EXPLICIT_REJECTION' if c['status'] == 'REJECTED' else 'LOCAL_SCENARIO_PASS'
        for col in before.columns:
            if col not in ['state','history_json','current_refs_json','current_reasons_json']: assert a[col] == b[col]
        history = json.loads(b.history_json);assert history[:-1] == json.loads(a.history_json)
        h = dict(version=21,artifact='reports_v3/asr_v21/cases.json',case_id=c['case_id'],mode='cohort',state=state,original_status=c['status'],reason=c.get('reason',''))
        assert history[-1] == h and b.state == state and json.loads(b.current_refs_json) == [h['artifact']+'#'+h['case_id']]
        assert json.loads(b.current_reasons_json) == ([c['reason']] if c['status'] == 'REJECTED' else [])
    states = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY','PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY']
    for s,g in [(summary['coverage'],current)]+[(summary['coverage_by_model'][m],g) for m,g in current.groupby('model')]:
        assert s == dict(associations=len(g),distinct_events=len(g[['symbol','ex_date']].drop_duplicates()),state_counts={state:int(g.state.eq(state).sum()) for state in states},
            passed_events=len(g[g.state.eq('LOCAL_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()),primary_date_associations=int(g.date_primary_verified.eq(True).sum()))
    assert summary['case_counts'] == dict(Counter(c['status'] for c in cases))
    assert summary['rejection_reasons'] == dict(Counter(c['reason'] for c in cases if c['status'] == 'REJECTED'))
    assert summary['target_counts_by_model'] == {'asr':summary['case_counts']}
    assert summary['target_count'] == 9 and summary['event_count'] == 3 and summary['complete_component_batches'] == sum(len(c['batch_ids']) for c in cases) == 9
    assert summary['multi_batch_components'] == 0 and summary['source_history_references'] == sum(len(json.loads(h)) for h in current.history_json) == 323
    assert summary['qualified_win_rate'] is None and not summary['new_market_backtest'] and not summary['model_retrained'] and summary['original_overdue_batches_closed'] == 0
    tests = json.loads((PUB/'test_results.json').read_text());assert tests['passed'] and tests['model_unchanged']
    dump(PUB/'arithmetic_checks.json',checks);dump(PUB/'rejection_checks.json',rejections)
    sources = ['asr_terms_v21.py','audit_asr_terms_v21.py','test_terms_v21.py','test_terms_release_v21.py']
    result = dict(name='asr',status='PASS_SOURCE_AND_GAP_AUDIT_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        targets=9,events=3,passed_scenarios=len(checks),rejected_scenarios=len(rejections),independent_snapshots=sum(c['snapshots'] for c in checks),
        independent_receipts=sum(c['receipts'] for c in checks),arithmetic_error_cny='0.00' if checks else None,
        arithmetic_verification_performed=bool(checks),coverage_rows_checked=2038,untouched_coverage_rows=2029,
        frozen_files=len(spec['frozen_sha256']),reviewed_documents=5,verified_quotes=quotes,visual_pages=13,regression_tests=tests['tests_run'],qualified_win_rate=None,
        missing_mark_associations=sum(bool(c.get('missing_holding_dates')) for c in rejections),
        missing_holding_session_observations=sum(len(c.get('missing_holding_dates',[])) for c in rejections),
        unique_missing_security_dates=len({(c['symbol'],d) for c in rejections for d in c.get('missing_holding_dates',[])}),
        provider_suspension_observations=sum(s['tradestatus'] == '0' for c in rejections for s in c.get('provider_status',[])),
        network_requests=0,external_review='NOT_USED_USER_REQUEST',source_sha256={p:sha(ROOT/p) for p in sources},market_input_sha256=inputs,
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [spec_path,review_path]+sorted(PUB.glob('*.json'))+[PUB/'coverage.csv'] if p.name != 'evidence_audit.json'})
    dump(PUB/'evidence_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
