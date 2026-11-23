"""Independent modern issuer replay, all9 pauses, Decimal economics and6030 merge."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

# Reuse an already frozen independent auditor, never a producer or executor.
from check_economics_v129 import check_economics
from check_modern_change_v137a import check_change
from verify_inherited_pauses_v96a import sources as pause_sources
from verify_pause_rebinding_v130 import explanation
from verify_rights_replay_v113 import money, norm, stable_rows

ROOT = Path(__file__).resolve().parents[1]
TRACE_FIELDS = ('batches','candidates','simulated_journal','claims','physical_lots','tax_lots','h5_state')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def key(r): return tuple(r[k] for k in ('signal_date','model','slippage_bps'))


def unchanged(a, b):
    return (all(stable_rows(a[k]) == stable_rows(b[k]) for k in ('orders','equity')) and
            all(norm(a[k]) == norm(b[k]) for k in TRACE_FIELDS))


def possible_proof(detail, u, side, facts, interval=None):
    """Independently check every existing no-fill fact against this new trace."""
    if u['reason'] not in (('ENTRY_BAR_MISSING','MISSING_CURRENT_BAR') if side == 'buy' else ('MISSING_CURRENT_BAR',)): return False
    orders = [o for o in detail['orders'] if (o['symbol'],o['date'],o['side']) == (u['symbol'],u['date'],side)]
    if len(orders) != 1: return False
    o = orders[0]
    if not (o['status'] == 'BLOCKED' and o['filled_qty'] == 0 and o['reason'] == 'MISSING_CURRENT_BAR'
            and all(o.get(k) is None for k in ('price','notional','fees','cash_after'))): return False
    dated = any((f['symbol'],f['exact_opening_date']) == (u['symbol'],u['date']) for f in facts)
    if interval is not None:
        dated |= u['symbol'] == interval['symbol'] and interval['start_date'] <= u['date'] < interval['end_date']
    if not dated: return False
    if side == 'sell': return True
    cs = [c for c in detail['candidates'] if (c['symbol'],c['entry_date']) == (u['symbol'],u['date'])]
    return (len(cs) == 1 and cs[0]['status'] == 'MISSING_CURRENT_BAR' and cs[0].get('batch_id') is None
            and o.get('batch_id') is None and not any(b['symbol'] == u['symbol'] for b in detail['batches']))


def qty_at(detail, symbol, day):
    return sum((j['quantity'] if j['kind'] in ('buy','MIXED_SHARE_CREDIT') else -j['quantity'])
        for j in detail['simulated_journal'] if j.get('symbol') == symbol and j['date'] <= day
        and j['kind'] in ('buy','sell','MIXED_SHARE_CREDIT'))


def check_snapshots(detail, frames):
    for snap in detail['equity']:
        if snap['state'] != 'KNOWN_DIAGNOSTIC': continue
        day = snap['date']
        cash = D(200000) + sum((D(j['cash_delta']) for j in detail['simulated_journal'] if j['date'] <= day), D(0))
        assert cash == D(snap['cash'])
        qty = {s:qty_at(detail,s,day) for s in frames}
        qty = {s:q for s,q in qty.items() if q}
        assert all(q >= 0 for k in ('physical_shares','tax_shares') for q in snap[k].values())
        assert qty == {s:q for s,q in snap['physical_shares'].items() if q} == {s:q for s,q in snap['tax_shares'].items() if q}
        stock = D(0)
        for symbol, quantity in qty.items():
            f = frames[symbol]; dates = f.index[f.index <= pd.Timestamp(day)]
            assert len(dates)
            stock += D(str(f.at[dates[-1], 'raw_close'])) * quantity
        assert money(stock) == D(snap['stock_value'])
        assert D(snap['nav_cny']) == money(cash + D(snap['stock_value']) + D(snap['dividend_receivable']) - D(snap['dividend_tax_reserve']))


def run(protocol):
    audit_spec = read(protocol); spec = read(audit_spec['replay_protocol'])
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, digest in {**spec['frozen_sha256'], **audit_spec['frozen_sha256']}.items(): assert sha(p) == digest,p
    public, data = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    verified_public, classified_data = ROOT / audit_spec['report_directory'], ROOT / audit_spec['data_directory']
    if verified_public.exists() or classified_data.exists(): raise FileExistsError('Write-once corrected audit')
    verified_public.mkdir(parents=True); classified_data.mkdir(parents=True)
    summary = read(public / 'summary.json')
    assert summary['protocol_sha256'] == sha(audit_spec['replay_protocol'])
    for p,digest in summary['output_sha256'].items(): assert sha(p) == digest,p
    source_audit = read(spec['source_audit'])
    assert source_audit['status'] == 'PASS_V136_ALL82_CENSUS_TWO_MODERN_ISSUER_EVENTS'
    assert source_audit['source_facts_sha256'] == sha(spec['source_facts'])
    assert source_audit['accepted_events'] == read(spec['source_facts'])['accepted_events']
    events = [dict(e, event_key=e['symbol'] + ':' + e['ex_date']) for e in source_audit['accepted_events']]
    assert len(events) == 2
    source = read(spec['v94_protocol'])
    catalog = pd.read_csv(ROOT / spec['catalog'])
    for e in events:
        row = catalog[catalog.symbol.eq(e['symbol']) & catalog.ex_date.eq(e['ex_date'])]
        assert len(row) == 1 and row.iloc[0].record_date == e['record_date']
        assert row.iloc[0].record_date_primary_verified == True
    records, replacement_shas = {}, {}
    with gzip.open(data / 'cases.jsonl.gz','rt') as f:
        for line in f:
            row = json.loads(line); k = key(row['result']); assert k not in records
            records[k] = row; replacement_shas[k] = hashlib.sha256(line.encode()).hexdigest()
    assert set(records) == {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    assert len(records) == spec['expected_replays'] == len(spec['anchors']) * 9
    prior_rights = {}
    for source_kind in spec['economic_sources'][1:]:
        kind = source_kind['kind']
        with gzip.open(ROOT / source_kind['path'],'rt') as stream:
            for line in stream:
                row = json.loads(line)
                prior_rights[key(row['result'])] = (row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),kind)
    manifest = read('data_research/asr_v8/manifest.json')
    bar_files = {r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    symbols = {c['symbol'] for r in records.values() for c in r['replay_detail']['candidates']}
    frames = {}
    for symbol in symbols:
        info = bar_files[symbol]; p = 'data_research/asr_v8/' + info['file']; assert sha(p) == info['sha256']
        frames[symbol] = pd.read_parquet(ROOT / p).set_index('date').sort_index()
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'],parse_dates=['date']).date)
    rights = {e['event_id']:e for p in audit_spec['rights_terms_audits'] for e in read(p)['accepted_events']}
    assert len(rights) == 8
    buys,sells,interval = read(spec['buy_facts']),read(spec['sell_facts']),read(spec['interval_audit'])['fact']
    pauses = read(spec['pause_bindings'])['facts']
    pause_totals = pause_sources(pauses)
    assert len(pauses) == 9 and pause_totals == dict(source_documents=18, source_pages=19, quote_spans=20)
    previous = dict(zip(sessions[1:].strftime('%Y-%m-%d'), sessions[:-1].strftime('%Y-%m-%d')))
    possible, interrupts, merged, gaps, classified = [], [], [], [], []
    changed, preserved, old_resolved, premature, fill_delta = 0, 0, 0, 0, 0
    first_changed = None
    checked_issuer_claims = []
    with gzip.open(ROOT / spec['original_cases'],'rt') as original, gzip.open(ROOT / spec['parent_classifications'],'rt') as parents:
        for old_line, parent_line in zip(original,parents,strict=True):
            original_detail,parent = json.loads(old_line),json.loads(parent_line)
            prior = parent['result']; k = key(prior); assert key(original_detail['result']) == k
            old,economic_sha,kind = prior_rights.get(k,(original_detail,hashlib.sha256(old_line.encode()).hexdigest(),'v95a'))
            assert parent['economic_case_line_sha256'] == economic_sha and parent['economic_source_kind'] == kind
            selected = {c['symbol'] for c in old.get('candidates',[])}
            targets = [e for e in events if e['symbol'] in selected and prior['signal_date'] <= e['record_date'] <= prior['end_date']]
            if targets: possible.append(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],event_keys=[e['event_key'] for e in targets]))
            stop = prior.get('first_interruption')
            if stop and any((stop.get('symbol'),stop.get('ex_date')) == (e['symbol'],e['ex_date']) for e in events):
                interrupts.append(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],stop=stop))
            result,detail = prior,old
            if k in records:
                record = records[k]; result,detail = record['result'],record['replay_detail']
                assert record['parent_classification_line_sha256'] == hashlib.sha256(parent_line.encode()).hexdigest()
                assert record['prior_economic_case_line_sha256'] == economic_sha and record['prior_economic_source_kind'] == kind
                same = unchanged(old,detail); assert same is record['original_economic_trace_unchanged']
                cutoff = min((e['record_date'] for e in targets),default=None)
                assert cutoff == record['earliest_possible_change_record_close']
                if same:
                    assert result == prior
                    assert record['freshly_checked_opening_explanations'] == dict(buy=[],sell=[],interval=[],inherited=[])
                else:
                    assert cutoff is not None; check_change(record,old,events,cutoff,buys,sells,interval,pauses,previous); changed += 1
                    if first_changed is None: first_changed = (deepcopy(record),deepcopy(old),cutoff)
                    if result['first_interruption'] and stop and result['first_interruption']['date'] < stop['date']: premature += 1
                issuer_claims = check_economics(record,frames,rights,sessions)
                checked_issuer_claims.extend(dict(signal_date=k[0], model=k[1], slippage_bps=k[2], **c) for c in issuer_claims if c['event_id'].startswith('v136_'))
                check_snapshots(detail,frames)
                fill_delta += len([o for o in detail['orders'] if o['filled_qty']]) - len([o for o in old['orders'] if o['filled_qty']])
                economic_sha,kind = replacement_shas[k],'v137'
            else: preserved += 1
            if prior['net_return'] is not None:
                assert result == prior and (k not in records or records[k]['original_economic_trace_unchanged']); old_resolved += 1
            merged.append(result)
            classified.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=economic_sha,
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),execution_replayed=k in records))
            ident = dict(signal_date=k[0],model=k[1],slippage_bps=k[2])
            gaps.extend(dict(**ident,stage='SOURCE_INPUT',**u) for u in result.get('unknown_execution_inputs',[]))
            if result.get('first_interruption'):
                s = result['first_interruption'];gaps.append(dict(**ident,stage='ACCOUNT_INTERRUPTION',date=s['date'],symbol=s.get('symbol',''),reason=s['reason']))
            for lot in detail.get('physical_lots',[]):
                if lot['quantity']: gaps.append(dict(**ident,stage='UNSOLD_POSITION',date=result['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or D(c['locked_tax']) != D(c['tax_paid']) for c in detail.get('claims',[])):
                gaps.append(dict(**ident,stage='UNSETTLED_RIGHT_OR_TAX',date=result['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
    rebuilt = dict(scanned_cases=len(merged),possible_cases=possible,target_interruptions=interrupts,anchors=sorted({r['signal_date'] for r in possible}))
    assert rebuilt == read(spec['census']) and rebuilt['anchors'] == spec['anchors']
    assert len(merged) == 6030 and merged == read(public / 'case_results.json')
    assert preserved == 6030-len(records) and changed == summary['changed_traces']
    assert len(records)-changed == summary['traces_unchanged']
    for field in ('new_http_requests','new_model_fits','new_unseen_return_samples'): assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_promoted'] is summary['continuous_account'] is False
    assert summary['original_signals_unchanged'] is True
    totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else 'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in merged)
    assert old_resolved == read(spec['parent_audit'])['totals']['resolved']
    assert totals['resolved'] == summary['resolved_cases'] >= old_resolved
    frame = pd.DataFrame(merged)
    for bps,comparison in zip(spec['cost_scenarios_bps'],summary['comparisons'],strict=True):
        values = frame[frame.slippage_bps.eq(bps)].pivot(index='signal_date',columns='model',values='net_return').reindex(columns=spec['models'])
        common = values.dropna(); models = spec['models']
        expected = dict(slippage_bps=bps,scheduled_cohorts=len(values),common_resolved_cohorts=len(common),unresolved_or_immature_cohorts=len(values)-len(common),
            complete_case_means_are_conditional_not_full_period=True,
            conditional_mean_net_returns={m:float(common[m].mean()) for m in models},
            conditional_positive_sleeve_frequencies={m:float(common[m].gt(0).mean()) for m in models},
            conditional_mean_paired_differences={a+'__minus__'+b:float((common[a]-common[b]).mean()) for a,b in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]},
            full_period_mean_net_returns=None,continuous_account_return=None,statistical_significance=None,qualified_win_rate=None)
        assert comparison == expected
    controls = []
    record,old,cutoff = first_changed
    for mutation in ('prefix_cash','record_clock','record_date','nonexistent_entitlement','fake_return','fake_proof'):
        changed_record,old_copy = deepcopy(record),deepcopy(old)
        if mutation == 'prefix_cash': changed_record['replay_detail']['equity'][0]['cash'] = '199999.99'
        elif mutation == 'record_clock': old_copy['result']['first_interruption']['clock'] = 'PRE_OPEN'
        elif mutation == 'record_date': old_copy['result']['first_interruption']['record_date'] = '2013-06-19'
        elif mutation == 'nonexistent_entitlement': changed_record['replay_detail']['simulated_journal'] = []
        elif mutation == 'fake_return': changed_record['result']['net_return'] = 0.01
        else: changed_record['freshly_checked_opening_explanations']['sell'].append(dict(reason='MISSING_PREVIOUS_SESSION'))
        assert changed_record != record or old_copy != old, ('ineffective negative control',mutation)
        try: check_change(changed_record,old_copy,events,cutoff,buys,sells,interval,pauses,previous)
        except (AssertionError,KeyError): controls.append(mutation);continue
        raise AssertionError('Accepted negative: ' + mutation)
    for mutation in ('end_cash','order_fee','share_quantity'):
        changed_record = deepcopy(record)
        if mutation == 'end_cash': changed_record['result']['end_cash_cny'] = '200000'
        elif mutation == 'order_fee':
            next(o for o in changed_record['replay_detail']['orders'] if o['filled_qty'])['fees'] = '0'
        else:
            next(j for j in changed_record['replay_detail']['simulated_journal'] if j['kind'] == 'buy')['quantity'] += 1
        assert changed_record != record
        try: check_economics(changed_record,frames,rights,sessions)
        except (AssertionError,KeyError,ValueError): controls.append(mutation); continue
        raise AssertionError('Accepted economics negative: ' + mutation)
    # Choose an actually credited modern claim for tax/share negative controls;
    # this is an auditor test selection, never a return-based market selection.
    probe_record = next(r for r in records.values() if any(c['event']['event_id'].startswith('v136_') and c['active'] for c in r['replay_detail']['claims']))
    for mutation in ('modern_upfront_legacy', 'modern_net_foreign', 'modern_short_legacy', 'invented_new_share_age'):
        changed_record = deepcopy(probe_record)
        c = next(c for c in changed_record['replay_detail']['claims'] if c['event']['event_id'].startswith('v136_') and c['active'])
        if mutation == 'modern_upfront_legacy': c['upfront_tax'] = str(D(c['gross']) * D('.05'))
        elif mutation == 'modern_net_foreign': c['net_cash'] = str(D(c['gross']) * D('.9'))
        elif mutation == 'modern_short_legacy': c['event']['announced_short_supplement_per_old_share'] = str(D(c['event']['cash_per_share']) * D('.15'))
        else:
            next(l for l in changed_record['replay_detail']['tax_lots'] if l.get('event_id') == c['event']['event_id'])['acquired'] = c['event']['credit_date']
        assert changed_record != probe_record
        try: check_economics(changed_record,frames,rights,sessions)
        except (AssertionError,KeyError,ValueError): controls.append(mutation); continue
        raise AssertionError('Accepted modern economics negative: ' + mutation)
    # Exercise every inherited interval's zero-fill, resumption and previous-
    # session predicates even if no newly changed trajectory needs that fact.
    for fact in pauses:
        days = [str(d.date()) for d in sessions if str(d.date()) >= fact['start_date']
            and (str(d.date()) > fact['start_date'] or fact['start_precision'] == 'OPEN')
            and (str(d.date()) < fact['end_date'] or str(d.date()) == fact['end_date'] and fact['end_kind'] != 'RESUMPTION_EXCLUSIVE')]
        assert days
        u = dict(symbol=fact['symbol'], date=days[0], reason='MISSING_CURRENT_BAR')
        order = dict(**u, side='sell', status='BLOCKED', filled_qty=0,
            price=None, notional=None, fees=None, cash_after=None)
        probe = dict(orders=[order])
        assert explanation(u,probe,pauses,previous)['fact_id'] == fact['fact_id']
        for mutation,field,value in [('buy','side','buy'),('filled','filled_qty',100),
            ('priced','price','1'),('status','status','FILLED')]:
            altered = deepcopy(probe); altered['orders'][0][field] = value
            assert altered != probe and explanation(u,altered,pauses,previous) is None
            controls.append(fact['fact_id'] + '_' + mutation)
        altered = deepcopy(probe); altered['orders'].append(deepcopy(order))
        assert explanation(u,altered,pauses,previous) is None
        controls.append(fact['fact_id'] + '_duplicate')
        next_day = str(sessions[sessions.get_loc(pd.Timestamp(days[0]))+1].date())
        prev_u = dict(u,date=next_day,reason='MISSING_PREVIOUS_SESSION')
        prev_probe = dict(orders=[dict(order,date=next_day,reason=prev_u['reason'])])
        assert explanation(prev_u,prev_probe,pauses,previous)['checked_suspended_date'] == days[0]
        if fact['end_kind'] == 'RESUMPTION_EXCLUSIVE':
            end_u = dict(u,date=fact['end_date']); end_probe = dict(orders=[dict(order,date=end_u['date'])])
            assert explanation(end_u,end_probe,pauses,previous) is None
            controls.append(fact['fact_id'] + '_resumption_current_bar')
    table = pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps'])
    table.to_csv(verified_public / 'ordered_gap_queue.csv',index=False,mode='x')
    primary = table[table.slippage_bps.eq(10)]; queues = {}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part = primary[primary.stage.eq(stage)]
        grouped = part.groupby(['date','symbol','reason']).agg(affected_case_rows=('model','size'),signal_dates=('signal_date',lambda x:'|'.join(sorted(set(x)))),models=('model',lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(verified_public / name,index=False,mode='x'); queues[stage] = dict(primary_rows=len(part),unique_date_symbol_reason=len(grouped))
    with (classified_data / 'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as f:
        for r in classified: f.write((json.dumps(r,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
    audit = dict(status='PASS_V137_TWO_MODERN_RIGHTS_ALL9PAUSES_FEES_CASH_SHARES_6030_MERGE',
        verified_at=datetime.now(timezone.utc).isoformat(),auditor_sha256=sha(__file__),protocol_sha256=sha(protocol),
        imports_producer_or_executor=False,reused_independent_economics_auditor='research/check_economics_v129.py',
        added_modern_issuer_events=2,source_pause_totals=pause_totals,all_cases_census_verified=6030,replayed_cases=len(records),unchanged_traces=len(records)-changed,changed_traces=changed,
        interruptions_moved_before_old_stop=premature,unreplayed_parent_results_preserved=preserved,prior_resolved_preserved=old_resolved,
        totals=dict(totals),newly_resolved_cases=totals['resolved']-old_resolved,
        economic_source_case_counts=dict(Counter(r['economic_source_kind'] for r in classified)),simulated_fill_row_count_delta=fill_delta,
        freshly_revalidated_no_fill_proofs={name:sum(len(r['freshly_checked_opening_explanations'][name]) for r in records.values()) for name in ('buy','sell','interval','inherited')},
        primary_gap_stage_counts=primary.stage.value_counts().to_dict(),primary_queues=queues,
        checked_modern_issuer_claims=checked_issuer_claims,negative_controls_rejected=controls,new_model_fits=0,new_http_requests=0,new_unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [verified_public/'ordered_gap_queue.csv',verified_public/'source_input_queue.csv',verified_public/'interruption_queue.csv',classified_data/'classifications.jsonl.gz']})
    with (verified_public / 'verification.json').open('x') as f:
        json.dump(audit,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps({k:v for k,v in audit.items() if k not in ('output_sha256','checked_modern_issuer_claims','negative_controls_rejected')},ensure_ascii=False))


if __name__ == '__main__':
    import socket
    from unittest.mock import patch
    def offline(*args, **kwargs): raise AssertionError('Modern replay audit must be offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
