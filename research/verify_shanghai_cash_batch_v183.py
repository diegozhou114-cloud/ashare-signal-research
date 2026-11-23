"""Reconcile a pure cash event and its full historical comparison population."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

from check_cash_change_v139 import check_change
from check_cash_economics_v139 import check_economics
from verify_cash_replay_v139 import ROOT, check_snapshots, key, read, sha, unchanged
from verify_inherited_pauses_v96a import sources as pause_sources


def packet(name):
    with gzip.open(ROOT / name, 'rt') as stream:
        for line in stream:
            yield json.loads(line), hashlib.sha256(line.encode()).hexdigest()


def write(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def run(protocol):
    conf = read(protocol)
    spec = read(conf['replay_protocol'])
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in {**spec['frozen_sha256'], **conf['frozen_sha256']}.items():
        assert sha(name) == digest, name
    report_dir = spec['report_directory']
    summary = read(report_dir + '/summary.json')
    assert summary['protocol_sha256'] == sha(conf['replay_protocol'])
    for name, digest in summary['output_sha256'].items():
        assert sha(name) == digest, name
    source = read(spec['source_terms'])
    assert source['status'] == conf['source_status']
    events = {e['event_id']:e for e in source['accepted_events']}
    assert len(events) == 2
    catalog = pd.read_csv(ROOT / spec['catalog'])
    for event in events.values():
        row, = catalog.loc[catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])].to_dict('records')
        assert row['record_date'] == event['record_date'] and row['record_date_primary_verified']
    source_calendar = read(spec['v94_protocol'])['calendar']
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT / source_calendar, parse_dates=['date']).date)
    days = sessions.strftime('%Y-%m-%d')
    previous = dict(zip(days[1:], days[:-1]))
    records = {}
    for record, digest in packet(spec['data_directory'] + '/cases.jsonl.gz'):
        identity = key(record['result'])
        assert identity not in records
        records[identity] = record, digest
    assert set(records) == {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    rights = {e['event_id']:e for p in conf['rights_terms_audits'] for e in read(p)['accepted_events']}
    assert all(rights[identity] == event for identity,event in events.items())
    manifests = read('data_research/asr_v8/manifest.json')
    selected = {c['symbol'] for record, _ in records.values() for c in record['replay_detail']['candidates']}
    frames = {}
    for entry in manifests['results']:
        if entry['ok'] and entry['symbol'] in selected:
            info = entry['bars']
            name = 'data_research/asr_v8/' + info['file']
            assert sha(name) == info['sha256']
            frames[entry['symbol']] = pd.read_parquet(ROOT / name).set_index('date').sort_index()
    assert set(frames) == selected
    buys, sells = read(spec['buy_facts']), read(spec['sell_facts'])
    interval = read(spec['interval_audit'])['fact']
    pauses = read(spec['pause_bindings'])['facts']
    assert len(pauses) == 9 and pause_sources(pauses) == dict(source_documents=18, source_pages=19, quote_spans=20)
    replacements = {}
    for item in spec['economic_sources'][1:]:
        for record, digest in packet(item['path']):
            replacements[key(record['result'])] = record['replay_detail'], digest, item['kind']
    merged, possible, interruptions, new_claims, gaps = [], [], [], [], []
    old_resolved = changed = 0
    seen = set()
    for (original, digest), (parent, parent_digest) in zip(packet(spec['original_cases']), packet(spec['parent_classifications']), strict=True):
        prior = parent['result']
        identity = key(prior)
        assert identity not in seen and identity == key(original['result'])
        seen.add(identity)
        old, digest, kind = replacements.get(identity, (original, digest, 'v95a'))
        assert (kind, digest) == (parent['economic_source_kind'], parent['economic_case_line_sha256'])
        identity_fields = dict(zip(('signal_date','model','slippage_bps'), identity))
        if 'candidates' not in old:
            assert prior['state'] == 'IMMATURE_H5_AT_FROZEN_END'
        candidates = {r['symbol'] for r in old.get('candidates', [])}
        targets = [e for e in events.values() if e['symbol'] in candidates
                   and identity[0] <= e['record_date'] <= prior['end_date']]
        if targets:
            possible.append(dict(**identity_fields,event_keys=[e['symbol']+':'+e['ex_date'] for e in targets]))
        stop = prior.get('first_interruption')
        if stop and any((stop.get('symbol'),stop.get('ex_date')) == (e['symbol'],e['ex_date']) for e in events.values()):
            interruptions.append(dict(**identity_fields,stop=stop))
        result, detail = prior, old
        if identity in records:
            record, packet_digest = records[identity]
            result, detail = record['result'], record['replay_detail']
            assert record['parent_classification_line_sha256'] == parent_digest
            assert record['prior_economic_case_line_sha256'] == digest and record['prior_economic_source_kind'] == kind
            same = unchanged(old, detail)
            assert same is record['original_economic_trace_unchanged']
            cutoff = min((e['record_date'] for e in targets),default=None)
            assert cutoff == record['earliest_possible_change_record_close']
            if same:
                assert result == prior and not any(record['freshly_checked_opening_explanations'].values())
            else:
                assert cutoff is not None
                check_change(record, old, targets, cutoff, buys, sells, interval, pauses, previous)
                changed += 1
            clips = check_economics(record, frames, rights, sessions)
            check_snapshots(detail, frames)
            new_claims.extend(dict(**identity_fields, **c) for c in clips if c['event_id'] in events)
            for claim in detail['claims']:
                event_id = claim['event']['event_id']
                if event_id not in events:
                    continue
                event = events[event_id]
                assert claim['event'] == event and claim['active'] and claim['paid']
                assert D(claim['upfront_tax']) == 0
                if event['symbol'] == 'sh600598':
                    assert claim['original_qty'] == claim['remaining_qty'] == 700
                    assert D(claim['gross']) == D(claim['net_cash']) == 294
                    assert D(claim['tax_paid']) == 0
                    assert result['net_return'] is None
                else:
                    assert claim['original_qty'] == 600 and claim['remaining_qty'] == 0
                    assert D(claim['gross']) == D(claim['net_cash']) == D('198.42')
                    assert D(claim['tax_paid']) == D(claim['locked_tax']) == D('39.68')
                    assert result['net_return'] is not None and not result['reasons']
            digest, kind = packet_digest, conf['economic_source_kind']
        if prior['net_return'] is not None:
            old_resolved += 1
            assert result == prior and (identity not in records or records[identity][0]['original_economic_trace_unchanged'])
        merged.append(dict(result=result, economic_source_kind=kind, economic_case_line_sha256=digest,
            parent_classification_line_sha256=parent_digest, execution_replayed=identity in records))
        gaps.extend(dict(**identity_fields, stage='SOURCE_INPUT', **u) for u in result.get('unknown_execution_inputs', []))
        stop = result.get('first_interruption')
        if stop:
            gaps.append(dict(**identity_fields, stage='ACCOUNT_INTERRUPTION', date=stop['date'], symbol=stop.get('symbol',''), reason=stop['reason']))
        for lot in detail.get('physical_lots', []):
            if lot['quantity']:
                gaps.append(dict(**identity_fields, stage='UNSOLD_POSITION', date=result['end_date'], symbol=lot['symbol'],
                                 reason='POSITION_RETAINED', quantity=lot['quantity']))
        if any(not c['active'] or not c['paid'] or c['remaining_qty'] or D(c['locked_tax']) != D(c['tax_paid']) for c in detail.get('claims', [])):
            gaps.append(dict(**identity_fields, stage='UNSETTLED_RIGHT_OR_TAX', date=result['end_date'], symbol='', reason='KNOWN_CLAIM_OPEN'))
    results = [r['result'] for r in merged]
    assert len(results) == 6030 and results == read(report_dir + '/case_results.json')
    assert dict(scanned_cases=len(results),possible_cases=possible,target_interruptions=interruptions,
        anchors=sorted({r['signal_date'] for r in possible})) == read(spec['census'])
    assert len(new_claims) == changed == summary['changed_traces'] == conf['expected_changed_traces']
    assert old_resolved == read(spec['parent_audit'])['totals']['resolved']
    totals = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else
        'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved'] == summary['resolved_cases'] >= old_resolved
    assert summary['qualified_win_rate'] is None and summary['model_promoted'] is False
    assert all(summary[k] == 0 for k in ('new_http_requests','new_model_fits','new_unseen_return_samples'))
    frame = pd.DataFrame(results)
    comparisons = []
    for bps, row in zip(spec['cost_scenarios_bps'],summary['comparisons'],strict=True):
        values = frame[frame.slippage_bps.eq(bps)].pivot(index='signal_date',columns='model',values='net_return')
        common = values.dropna()
        assert set(values) == set(spec['models']) and row['slippage_bps'] == bps
        assert row['common_resolved_cohorts'] == len(common) and row['scheduled_cohorts'] == len(values)
        assert row['unresolved_or_immature_cohorts'] == len(values)-len(common)
        assert row['conditional_positive_sleeve_frequencies'] == {m:float(common[m].gt(0).mean()) for m in values}
        assert row['conditional_mean_net_returns'] == {m:float(common[m].mean()) for m in values}
        assert row['conditional_mean_paired_differences'] == {
            a+'__minus__'+b:float((common[a]-common[b]).mean()) for a,b in
            [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]}
        comparisons.append(row)
    public, data = ROOT / conf['report_directory'], ROOT / conf['data_directory']
    if public.exists() or data.exists():
        raise FileExistsError('Write-once replay audit')
    public.mkdir(parents=True)
    data.mkdir(parents=True)
    table = pd.DataFrame(gaps).sort_values(['date','signal_date','symbol','model','slippage_bps'])
    ordered = public/'ordered_gap_queue.csv'
    table.to_csv(ordered,index=False,mode='x')
    primary = table[table.slippage_bps.eq(spec['primary_cost_bps'])]
    queue_files, queue_counts = [], {}
    for stage,name in [('SOURCE_INPUT','source_input_queue.csv'),('ACCOUNT_INTERRUPTION','interruption_queue.csv')]:
        grouped = primary[primary.stage.eq(stage)].groupby(['date','symbol','reason']).agg(
            affected_case_rows=('model','size'),signal_dates=('signal_date',lambda x:'|'.join(sorted(set(x)))),
            models=('model',lambda x:'|'.join(sorted(set(x))))).reset_index().sort_values(['date','symbol','reason'])
        grouped.to_csv(public/name,index=False,mode='x')
        queue_files.append(public/name)
        queue_counts[stage] = dict(unique_date_symbol_reason=len(grouped), reasons=dict(Counter(grouped.reason)))
    classifications = data/'classifications.jsonl.gz'
    with classifications.open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
    audit = dict(status='PASS_V183_TWO_SHANGHAI_CASH_AUDITS_AND_6030_CASE_MERGE',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol), totals=dict(totals), account_replays=len(records), changed_traces=changed,
        prior_resolved_preserved=old_resolved,newly_resolved_cases=totals['resolved']-old_resolved,checked_claims=new_claims,
        economic_source_case_counts=dict(Counter(r['economic_source_kind'] for r in merged)),comparisons=comparisons,
        primary_queues=queue_counts,primary_changed=[dict(signal_date=r['result']['signal_date'],model=r['result']['model'],
            net_pnl_cny=r['result']['net_pnl_cny'],next_stop=r['result']['first_interruption'])
            for r,_ in records.values() if r['result']['slippage_bps']==spec['primary_cost_bps']
            and not r['original_economic_trace_unchanged']],
        qualified_win_rate=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in (ordered,*queue_files,classifications)})
    write(public/'verification.json',audit)
    print({k:audit[k] for k in ('status','totals','account_replays','changed_traces','newly_resolved_cases','primary_changed')})


if __name__ == '__main__':
    def offline(*args,**kwargs):
        raise AssertionError('Replay audit must stay offline')
    with patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline), patch.object(socket,'getaddrinfo',offline):
        run(sys.argv[1])
