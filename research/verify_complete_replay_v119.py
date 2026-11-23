"""Independent 6030-case binding, 18-replay cash/share/tax and prefix audit."""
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

from verify_rights_replay_v113 import check_economics, stable_rows
from verify_record_replay_v117a import check_snapshots, unchanged

ROOT = Path(__file__).resolve().parents[1]


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def key(row): return tuple(row[k] for k in ('signal_date','model','slippage_bps'))


def check_changed(record, old, events, cutoff, frames, sessions):
    detail,result = record['replay_detail'],record['result']
    assert detail['candidates'] == old['candidates']
    for field in ('orders','equity'):
        assert stable_rows([r for r in old[field] if r['date'] < cutoff]) == stable_rows([r for r in detail[field] if r['date'] < cutoff])
    assert stable_rows(old['orders']) == stable_rows([o for o in detail['orders'] if o['date'] <= cutoff])
    assert old['simulated_journal'] == detail['simulated_journal'][:len(old['simulated_journal'])]
    stop = old['result']['first_interruption']
    assert stop['reason'] == 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE' and stop['date'] == cutoff
    assert any((e['symbol'],e['record_date'],e['ex_date']) == (stop['symbol'],stop['record_date'],stop['ex_date']) for e in events.values())
    # No new no-fill explanation is applicable in this fixed source-defined batch.
    assert record['freshly_checked_opening_explanations'] == dict(buy=[],sell=[],interval=[])
    expected = deepcopy(detail['result'])
    assert expected['state'] == 'RESOLVED_DEFERRED_RESET_SLEEVE' and expected['net_return'] is not None
    expected['state'] = 'RESOLVED_V119_COMPLETE_RIGHTS'
    assert result == expected
    assert result['future_entitlement_completeness_certified'] is False and result['actual_broker_reconciled'] is False
    claims = check_economics(record,frames,events,sessions); check_snapshots(detail,frames)
    assert claims
    for claim in detail['claims']:
        e = claim['event']
        if e['event_id'] not in events: continue
        old_lots = [l for l in detail['tax_lots'] if l['id'] == claim['lot_id']]
        assert len(old_lots) == 1 and old_lots[0]['acquired'] is not None
        acquired = pd.Timestamp(old_lots[0]['acquired'])
        sales = [j for j in detail['simulated_journal'] if j.get('symbol') == e['symbol'] and j['kind'] == 'sell']
        assert len(sales) == 1 and acquired < pd.Timestamp(sales[0]['date']) <= acquired + pd.DateOffset(months=1)
    return claims


def run(protocol):
    audit_spec = read(protocol); spec = read(audit_spec['replay_protocol'])
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p,digest in {**spec['frozen_sha256'],**audit_spec['frozen_sha256']}.items(): assert sha(p) == digest,p
    assert read(audit_spec['ledger_contract'])['status'] == 'PASS_V119A_THREE_SEALED_LEDGER_TESTS_AND_EXACT_EXECUTION_CONTRACT'
    source_audit = read(spec['source_audit']); events = source_audit['accepted_events']
    assert source_audit['status'] == 'PASS_V118A_ALL26_REVIEWED_TWO_COMPLETE_DERIVED_ZERO_EVENTS'
    assert source_audit['source_facts_sha256'] == sha(spec['source_facts']) and len(events) == 2
    rights = {e['event_id']:e for e in read(audit_spec['earlier_rights_audit'])['accepted_events'] + events}
    assert len(rights) == 4
    summary = read(spec['report_directory'] + '/summary.json')
    assert summary['protocol_sha256'] == sha(audit_spec['replay_protocol'])
    for p,digest in summary['output_sha256'].items(): assert sha(p) == digest,p
    records,replacement_shas = {},{}
    with gzip.open(ROOT / spec['data_directory'] / 'cases.jsonl.gz','rt') as stream:
        for line in stream:
            row = json.loads(line); k = key(row['result']); assert k not in records
            records[k] = row; replacement_shas[k] = hashlib.sha256(line.encode()).hexdigest()
    assert set(records) == {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    assert len(records) == spec['expected_replays'] == summary['account_replays'] == 18
    prior_replays = {}
    for field,kind in [('rights_cases','v113'),('record_cases','v117')]:
        with gzip.open(ROOT / spec[field],'rt') as stream:
            for line in stream:
                row = json.loads(line); prior_replays[key(row['result'])] = (row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),kind)
    source = read(spec['v94_protocol'])
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source['calendar'],parse_dates=['date']).date)
    manifest = read('data_research/asr_v8/manifest.json')
    bars = {r['symbol']:r['bars'] for r in manifest['results'] if r['ok']}
    symbols = {c['symbol'] for r in records.values() for c in r['replay_detail']['candidates']}
    frames = {}
    for symbol in symbols:
        info = bars[symbol]; path = 'data_research/asr_v8/' + info['file']; assert sha(path) == info['sha256']
        frames[symbol] = pd.read_parquet(ROOT / path).set_index('date').sort_index()
    merged,classified,gaps,possible,stops,claims,newly = [],[],[],[],[],[],[]
    preserved,changed,old_resolved,fill_delta = 0,0,0,0
    first_changed = None
    with gzip.open(ROOT / spec['original_cases'],'rt') as original,gzip.open(ROOT / spec['parent_classifications'],'rt') as parents:
        for old_line,parent_line in zip(original,parents,strict=True):
            base,parent = json.loads(old_line),json.loads(parent_line); prior = parent['result']; k = key(prior)
            assert key(base['result']) == k
            old,economic_sha,kind = prior_replays.get(k,(base,hashlib.sha256(old_line.encode()).hexdigest(),'v95a'))
            assert parent['economic_source_kind'] == kind and parent['economic_case_line_sha256'] == economic_sha
            selected = {c['symbol'] for c in old.get('candidates',[])}
            targets = [e for e in events if e['symbol'] in selected and prior['signal_date'] <= e['record_date'] <= prior['end_date']]
            if targets: possible.append(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],event_keys=[e['symbol'] + ':' + e['ex_date'] for e in targets]))
            stop = prior.get('first_interruption')
            if stop and any((stop.get('symbol'),stop.get('ex_date')) == (e['symbol'],e['ex_date']) for e in events):
                stops.append(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],stop=stop))
            result,detail = prior,old
            if k in records:
                record = records[k]; result,detail = record['result'],record['replay_detail']
                assert record['parent_classification_line_sha256'] == hashlib.sha256(parent_line.encode()).hexdigest()
                assert record['prior_economic_source_kind'] == kind and record['prior_economic_case_line_sha256'] == economic_sha
                same = unchanged(old,detail); assert same is record['original_economic_trace_unchanged']
                cutoff = min((e['record_date'] for e in targets),default=None)
                assert cutoff == record['earliest_possible_change_record_close']
                assert all(o['date'] < '2015-08-01' for o in detail['orders'] if o['filled_qty'])
                if same:
                    assert result == prior
                    check_economics(record,frames,rights,sessions); check_snapshots(detail,frames)
                else:
                    assert cutoff is not None
                    checked = check_changed(record,old,rights,cutoff,frames,sessions)
                    claims.extend(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],**c) for c in checked)
                    changed += 1
                    if first_changed is None: first_changed = (deepcopy(record),deepcopy(old),cutoff)
                fill_delta += sum(bool(o['filled_qty']) for o in detail['orders']) - sum(bool(o['filled_qty']) for o in old['orders'])
                economic_sha,kind = replacement_shas[k],'v119'
            else: preserved += 1
            if prior['net_return'] is not None:
                assert result == prior and (k not in records or records[k]['original_economic_trace_unchanged']); old_resolved += 1
            elif result['net_return'] is not None: newly.append(dict(signal_date=k[0],model=k[1],slippage_bps=k[2],net_return=result['net_return']))
            merged.append(result)
            classified.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=economic_sha,
                parent_classification_line_sha256=hashlib.sha256(parent_line.encode()).hexdigest(),execution_replayed=k in records))
            ident = dict(signal_date=k[0],model=k[1],slippage_bps=k[2])
            gaps.extend(dict(**ident,stage='SOURCE_INPUT',**u) for u in result.get('unknown_execution_inputs',[]))
            if result.get('first_interruption'):
                s = result['first_interruption']; gaps.append(dict(**ident,stage='ACCOUNT_INTERRUPTION',date=s['date'],symbol=s.get('symbol',''),reason=s['reason']))
            for lot in detail.get('physical_lots',[]):
                if lot['quantity']: gaps.append(dict(**ident,stage='UNSOLD_POSITION',date=result['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or D(c['locked_tax']) != D(c['tax_paid']) for c in detail.get('claims',[])):
                gaps.append(dict(**ident,stage='UNSETTLED_RIGHT_OR_TAX',date=result['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
    census = dict(scanned_cases=len(merged),possible_cases=possible,target_interruptions=stops,anchors=sorted({r['signal_date'] for r in possible}))
    assert census == read(spec['census']) and census['anchors'] == spec['anchors']
    assert len(merged) == 6030 and merged == read(spec['report_directory'] + '/case_results.json')
    assert preserved == 6012 and changed == summary['changed_traces'] == 9
    assert len(records)-changed == summary['traces_unchanged'] == 9
    assert old_resolved == 4362 and len(newly) == 9
    totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else 'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in merged)
    assert totals == dict(resolved=4371,unresolved_mature=1650,immature=9)
    assert summary['resolved_cases'] == totals['resolved']
    for field in ('new_http_requests','new_model_fits','new_unseen_return_samples'): assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_promoted'] is summary['continuous_account'] is False and summary['original_signals_unchanged'] is True
    frame = pd.DataFrame(merged)
    for comparison in summary['comparisons']:
        common = frame[frame.slippage_bps.eq(comparison['slippage_bps'])].pivot(index='signal_date',columns='model',values='net_return').dropna()
        assert len(common) == comparison['common_resolved_cohorts'] == 346
        for model in spec['models']:
            assert abs(float(common[model].mean()) - comparison['conditional_mean_net_returns'][model]) < 1e-15
            assert float(common[model].gt(0).mean()) == comparison['conditional_positive_sleeve_frequencies'][model]
        for a,b in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]:
            assert abs(float((common[a]-common[b]).mean()) - comparison['conditional_mean_paired_differences'][a+'__minus__'+b]) < 1e-15
        assert comparison['qualified_win_rate'] is comparison['full_period_mean_net_returns'] is comparison['statistical_significance'] is None
    negatives = []
    for mutation in ('prefix_cash','fake_return','fake_proof','fake_candidate','end_cash','dividend','share_credit','tax','broker_upgrade'):
        record,old,cutoff = deepcopy(first_changed)
        d = record['replay_detail']
        if mutation == 'prefix_cash': d['equity'][0]['cash'] = '199999.99'
        elif mutation == 'fake_return': record['result']['net_return'] = .01
        elif mutation == 'fake_proof': record['freshly_checked_opening_explanations']['sell'].append(dict(reason='MISSING_PREVIOUS_SESSION'))
        elif mutation == 'fake_candidate': d['candidates'][0]['symbol'] = 'sh000000'
        elif mutation == 'end_cash': record['result']['end_cash_cny'] = '200000'
        elif mutation == 'dividend': d['claims'][0]['net_cash'] = '191.00'
        elif mutation == 'share_credit': next(j for j in d['simulated_journal'] if j['kind'] == 'MIXED_SHARE_CREDIT')['quantity'] += 1
        elif mutation == 'tax': d['claims'][0]['tax_paid'] = '0'
        else: record['result']['actual_broker_reconciled'] = True
        try: check_changed(record,old,rights,cutoff,frames,sessions)
        except (AssertionError,KeyError,ValueError): negatives.append(mutation); continue
        raise AssertionError('Accepted negative: ' + mutation)
    public,data = ROOT / audit_spec['report_directory'],ROOT / audit_spec['data_directory']
    if public.exists() or data.exists(): raise FileExistsError('Write-once economic audit')
    public.mkdir(parents=True); data.mkdir(parents=True)
    table = pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps'])
    table.to_csv(public / 'ordered_gap_queue.csv',index=False,mode='x')
    primary = table[table.slippage_bps.eq(10)]; queues = {}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        part = primary[primary.stage.eq(stage)]
        grouped = part.groupby(['date','symbol','reason']).agg(affected_case_rows=('model','size'),signal_dates=('signal_date',lambda x:'|'.join(sorted(set(x)))),models=('model',lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(public / name,index=False,mode='x'); queues[stage] = dict(primary_rows=len(part),unique_date_symbol_reason=len(grouped))
    with (data / 'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in classified: stream.write((json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
    report = dict(status='PASS_V119_18_REPLAYS_9_NEWLY_COMPLETE_CASH_SHARES_TAX_6030_MERGE',
        verified_at=datetime.now(timezone.utc).isoformat(),auditor_sha256=sha(__file__),protocol_sha256=sha(protocol),
        imports_producer_or_executor=False,all_cases_census_verified=6030,replayed_cases=18,unchanged_traces=9,changed_traces=9,
        unreplayed_parent_results_preserved=preserved,prior_resolved_preserved=old_resolved,totals=dict(totals),
        newly_resolved_cases=newly,issuer_claim_checks=claims,simulated_fill_row_count_delta=fill_delta,
        primary_gap_stage_counts=primary.stage.value_counts().to_dict(),primary_queues=queues,
        economic_source_case_counts=dict(Counter(r['economic_source_kind'] for r in classified)),
        negative_controls_rejected=negatives,new_http_requests=0,new_model_fits=0,new_unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for folder in (public,data) for p in folder.iterdir() if p.is_file()})
    with (public / 'verification.json').open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print({k:v for k,v in report.items() if k not in ('output_sha256','newly_resolved_cases','issuer_claim_checks')})


if __name__ == '__main__': run(sys.argv[1])
