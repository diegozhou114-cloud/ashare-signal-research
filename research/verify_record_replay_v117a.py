"""Independent census, date overlay, economics, prefixes and full-result audit."""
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
from verify_rights_replay_v113 import check_economics, money, norm, stable_rows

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


def check_change(record, old, events, cutoff):
    detail, result = record['replay_detail'], record['result']
    assert detail['candidates'] == old['candidates']
    for field in ('orders','equity'):
        assert stable_rows([r for r in old[field] if r['date'] < cutoff]) == stable_rows([r for r in detail[field] if r['date'] < cutoff])
    assert stable_rows([r for r in old['orders'] if r['date'] <= cutoff]) == stable_rows([r for r in detail['orders'] if r['date'] <= cutoff])
    assert [j for j in old['simulated_journal'] if j['date'] < cutoff] == [j for j in detail['simulated_journal'] if j['date'] < cutoff]
    assert record['freshly_checked_opening_explanations'] == dict(buy=[],sell=[],interval=[])
    assert result == detail['result']  # No applicable new proof in this fixed batch.
    stop = result['first_interruption']
    if stop is not None:
        matches = [e for e in events if (e['symbol'],e['record_date'],e['ex_date']) ==
            (stop.get('symbol'),stop.get('record_date'),stop.get('ex_date'))]
        assert len(matches) == 1
        assert stop['reason'] == 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE'
        assert stop['clock'] == 'RECORD_CLOSE' and stop['date'] == matches[0]['record_date']
        assert qty_at(detail, stop['symbol'], stop['date']) > 0
    else:
        assert not any(qty_at(detail,e['symbol'],e['record_date']) for e in events
            if result['signal_date'] <= e['record_date'] <= result['end_date'])
    assert result['net_return'] is None, 'This date-only batch has no newly complete account'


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
    events = read(spec['source_audit'])['verified_date_events']
    assert events == read(spec['source_facts'])['events'] and len(events) == 20
    source = read(spec['v94_protocol'])
    old_catalog, catalog = pd.read_csv(ROOT / source['catalog']), pd.read_csv(data / 'catalog.csv')
    assert old_catalog.shape == catalog.shape and list(old_catalog) == list(catalog)
    expected_catalog = old_catalog.copy(); changes = []
    for e in events:
        mask = old_catalog.symbol.eq(e['symbol']) & old_catalog.ex_date.eq(e['ex_date']); assert mask.sum() == 1
        idx = old_catalog.index[mask][0]
        assert old_catalog.at[idx,'record_date'] == e['record_date'] and old_catalog.at[idx,'record_date_primary_verified'] == False
        expected_catalog.at[idx,'record_date_primary_verified'] = True
        changes.append(dict(event_key=e['event_key'],row=int(idx),record_date=e['record_date'],
            field='record_date_primary_verified',before=False,after=True,primary_announcement_id=e['primary_announcement_id']))
    pd.testing.assert_frame_equal(catalog,expected_catalog)
    assert read(data / 'catalog_changes.json') == changes
    records, replacement_shas = {}, {}
    with gzip.open(data / 'cases.jsonl.gz','rt') as f:
        for line in f:
            row = json.loads(line); k = key(row['result']); assert k not in records
            records[k] = row; replacement_shas[k] = hashlib.sha256(line.encode()).hexdigest()
    assert set(records) == {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    assert len(records) == spec['expected_replays'] == 189
    prior_rights = {}
    with gzip.open(ROOT / spec['rights_cases'],'rt') as f:
        for line in f:
            row = json.loads(line); prior_rights[key(row['result'])] = (row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),'v113')
    manifest = read('data_research/asr_v8/manifest.json')
    bar_files = {r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    symbols = {c['symbol'] for r in records.values() for c in r['replay_detail']['candidates']}
    frames = {}
    for symbol in symbols:
        info = bar_files[symbol]; p = 'data_research/asr_v8/' + info['file']; assert sha(p) == info['sha256']
        frames[symbol] = pd.read_parquet(ROOT / p).set_index('date').sort_index()
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'],parse_dates=['date']).date)
    rights = {e['event_id']:e for e in read(audit_spec['rights_terms_audit'])['accepted_events']}
    buys,sells,interval = read(spec['buy_facts']),read(spec['sell_facts']),read(spec['interval_audit'])['fact']
    possible, interrupts, merged, gaps, classified = [], [], [], [], []
    changed, preserved, old_resolved, premature, fill_delta = 0, 0, 0, 0, 0
    first_changed = None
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
                if same: assert result == prior
                else:
                    assert cutoff is not None; check_change(record,old,events,cutoff); changed += 1
                    if first_changed is None: first_changed = (deepcopy(record),deepcopy(old),cutoff)
                    if result['first_interruption'] and stop and result['first_interruption']['date'] < stop['date']: premature += 1
                    for u in detail['result']['unknown_execution_inputs']:
                        assert not possible_proof(detail,u,'buy',buys)
                        assert not possible_proof(detail,u,'sell',sells,interval)
                # The reused fee audit applies to this batch's actual source dates.
                assert all(o['date'] < '2015-08-01' for o in detail['orders'] if o['filled_qty'])
                check_economics(record,frames,rights,sessions); check_snapshots(detail,frames)
                fill_delta += len([o for o in detail['orders'] if o['filled_qty']]) - len([o for o in old['orders'] if o['filled_qty']])
                economic_sha,kind = replacement_shas[k],'v117'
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
    assert preserved == 5841 and changed == summary['changed_traces'] == 96
    assert len(records)-changed == summary['traces_unchanged'] == 93
    for field in ('new_http_requests','new_model_fits','new_unseen_return_samples'): assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_promoted'] is summary['continuous_account'] is False
    assert summary['original_signals_unchanged'] is True
    totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else 'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in merged)
    assert totals['resolved'] == summary['resolved_cases'] == old_resolved == 4362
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
        elif mutation == 'record_clock': changed_record['result']['first_interruption']['clock'] = 'PRE_OPEN'
        elif mutation == 'record_date': changed_record['result']['first_interruption']['record_date'] = '2013-06-19'
        elif mutation == 'nonexistent_entitlement': changed_record['replay_detail']['simulated_journal'] = []
        elif mutation == 'fake_return': changed_record['result']['net_return'] = 0.01
        else: changed_record['freshly_checked_opening_explanations']['sell'].append(dict(reason='MISSING_PREVIOUS_SESSION'))
        try: check_change(changed_record,old_copy,events,cutoff)
        except (AssertionError,KeyError): controls.append(mutation);continue
        raise AssertionError('Accepted negative: ' + mutation)
    table = pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps'])
    table.to_csv(verified_public / 'ordered_gap_queue.csv',index=False,mode='x')
    primary = table[table.slippage_bps.eq(10)]; queues = {}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part = primary[primary.stage.eq(stage)]
        grouped = part.groupby(['date','symbol','reason']).agg(affected_case_rows=('model','size'),signal_dates=('signal_date',lambda x:'|'.join(sorted(set(x)))),models=('model',lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(verified_public / name,index=False,mode='x'); queues[stage] = dict(primary_rows=len(part),unique_date_symbol_reason=len(grouped))
    with (classified_data / 'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as f:
        for r in classified: f.write((json.dumps(r,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
    audit = dict(status='PASS_V117A_189_REPLAYS_20_DATE_FLAGS_6030_RESULTS_CASH_SHARES_PREFIXES',
        verified_at=datetime.now(timezone.utc).isoformat(),auditor_sha256=sha(__file__),protocol_sha256=sha(protocol),
        imports_producer_or_executor=False,reused_independent_economics_auditor='research/verify_rights_replay_v113.py',
        date_only_events=20,all_cases_census_verified=6030,replayed_cases=189,unchanged_traces=93,changed_traces=96,
        interruptions_moved_before_old_stop=premature,unreplayed_parent_results_preserved=preserved,prior_resolved_preserved=old_resolved,
        totals=dict(totals),newly_resolved_cases=0,simulated_fill_row_count_delta=fill_delta,
        primary_gap_stage_counts=primary.stage.value_counts().to_dict(),primary_queues=queues,
        negative_controls_rejected=controls,new_model_fits=0,new_http_requests=0,new_unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [verified_public/'ordered_gap_queue.csv',verified_public/'source_input_queue.csv',verified_public/'interruption_queue.csv',classified_data/'classifications.jsonl.gz']})
    with (verified_public / 'verification.json').open('x') as f:
        json.dump(audit,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps({k:v for k,v in audit.items() if k!='output_sha256'},ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
