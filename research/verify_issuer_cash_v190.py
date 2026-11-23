"""Verify cash entitlements and the full-population H5 comparison."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import sys
from unittest.mock import patch

import pandas as pd

from asr_net_cohorts_v94 import BoundedFrames, common_comparisons
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write
import verify_cash_replay_v139 as cash_audit
from verify_shanghai_cash_batch_v183 import packet


def verify_claim(event, detail, claim):
    journal = detail['simulated_journal']
    symbol, record = event['symbol'], event['record_date']
    buys = [row for row in journal if row.get('symbol') == symbol and row['kind']=='buy']
    buy, = buys
    assert buy['date'] <= record and claim['event'] == event
    assert buy['quantity'] == claim['original_qty'] > 0
    amount = Decimal(event['cash_per_share']) * buy['quantity']
    assert Decimal(claim['gross']) == Decimal(claim['net_cash']) == amount and Decimal(claim['upfront_tax']) == 0
    known = {row['date'] for row in detail['equity'] if row['state']=='KNOWN_DIAGNOSTIC'}
    sold, tax = 0, Decimal(0)
    for row in journal:
        if row.get('symbol') != symbol or row['kind'] != 'sell' or row['date'] not in known:
            continue
        assert row['date'] > record
        sold += row['quantity']
        assert pd.Timestamp(row['date']) <= pd.Timestamp(buy['date']) + pd.DateOffset(months=1)
        tax += Decimal('.20') * Decimal(event['cash_per_share']) * row['quantity']
    assert claim['remaining_qty'] == buy['quantity'] - sold >= 0
    assert Decimal(claim['locked_tax']) == tax
    issued = [row for row in journal if row.get('event_id') == event['event_id']]
    payments = [row for row in issued if row['kind']=='cash_dividend']
    debits = [row for row in issued if row['kind']=='SIMULATED_TAX_DEBIT']
    assert Decimal(claim['tax_paid']) == -sum(Decimal(r['cash_delta']) for r in debits)
    assert 0 <= Decimal(claim['tax_paid']) <= tax
    assert claim['paid'] == (event['pay_date'] in known)
    assert [(row['date'],Decimal(row['cash_delta'])) for row in payments] == (
        [(event['pay_date'],amount)] if claim['paid'] else [])
    return dict(event_id=event['event_id'],qty=buy['quantity'],paid=claim['paid'],
                cash_cny=str(amount),sold_qty=sold,tax_paid_cny=claim['tax_paid'])


def run(protocol):
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    source = read(spec['source_terms'])
    events = {event['event_id']:event for event in source['accepted_events']}
    report = ROOT/spec['report_directory']
    replay = read(report/'summary.json')
    assert replay['protocol_sha256'] == sha(protocol) and not replay['model_promoted']
    assert replay['qualified_win_rate'] is None and replay['new_model_fits'] == 0
    for path, digest in replay['output_sha256'].items():
        assert sha(path) == digest
    new = {key(entry['result']):(entry,line) for entry,line in packet(spec['data_directory']+'/cases.jsonl.gz')}
    assert set(new) == {(a,m,b) for a in spec['anchors'] for m in spec['models'] for b in spec['cost_scenarios_bps']}
    frames = BoundedFrames()
    base_qty = cash_audit.qty_at

    def qty_at(detail, symbol, day):
        return base_qty(detail,symbol,day) + sum(row['quantity'] for row in detail['simulated_journal']
            if row['kind']=='SIMULATED_PURE_TRANSFER_CREDIT' and row['symbol']==symbol and row['date']<=day)

    merged, checks, gaps, primary = [], [], [], []
    expected = {key(row):row['event_keys'] for row in read(spec['census'])['possible_cases']}
    for old, parent, line, parent_line, kind in current_cases(spec):
        prior = parent['result']
        ident = key(prior)
        result, detail = prior, old
        if ident in new:
            entry, next_line = new[ident]
            assert (entry['parent_classification_line_sha256'],entry['prior_economic_case_line_sha256'],
                    entry['prior_economic_source_kind']) == (parent_line,line,kind)
            result, detail = entry['result'], entry['replay_detail']
            same = cash_audit.unchanged(old,detail)
            assert same == entry['original_economic_trace_unchanged']
            if same:
                assert result == prior
            else:
                cutoff = entry['earliest_possible_change_record_close']
                touched = [event for event in events.values()
                           if event['symbol']+':'+event['ex_date'] in expected[ident]]
                assert cutoff == min(event['record_date'] for event in touched)
                assert old['candidates'] == detail['candidates']
                for field in ('orders','equity','simulated_journal'):
                    left,right = ([row for row in side[field] if row['date'] < cutoff] for side in (old,detail))
                    assert cash_audit.stable_rows(left) == cash_audit.stable_rows(right)
                known = {r['date'] for r in detail['equity'] if r['state']=='KNOWN_DIAGNOSTIC'}
                for event in touched:
                    claim = [row for row in detail['claims'] if row['event']['event_id']==event['event_id']]
                    terminal_qty = qty_at(detail,event['symbol'],event['record_date'])
                    assert len(claim) == int(terminal_qty > 0 and event['record_date'] in known)
                    if claim:
                        checked=verify_claim(event,detail,claim[0])
                        checks.append(dict(signal_date=ident[0],model=ident[1],slippage_bps=ident[2],**checked))
                with patch.object(cash_audit,'qty_at',qty_at):
                    cash_audit.check_snapshots(detail,{row['symbol']:frames[row['symbol']] for row in detail['candidates']})
                if result['net_pnl_cny'] is not None:
                    pnl = Decimal(result['end_cash_cny']) - 200000
                    assert not result['reasons'] and result['end_physical_shares']==0
                    assert pnl == Decimal(result['net_pnl_cny'])
                    assert pnl == sum(Decimal(row['net_pnl_cny']) for row in detail['batches'])
                    assert result['sleeve_positive'] == (pnl > 0)
                if ident[2] == spec['primary_cost_bps']:
                    primary.append(dict(signal_date=ident[0],model=ident[1],net_pnl_cny=result['net_pnl_cny'],
                                        first_interruption=result['first_interruption']))
            line, kind = next_line, 'v190'
        if prior['net_return'] is not None:
            assert result == prior
        merged.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=line))
        if result.get('first_interruption') and ident[2] == spec['primary_cost_bps']:
            gaps.append(dict(signal_date=ident[0],model=ident[1],**result['first_interruption']))
    results = [row['result'] for row in merged]
    assert len(results) == 6030 and results == read(report/'case_results.json')
    totals = Counter('immature' if r['state']=='IMMATURE_H5_AT_FROZEN_END' else
                     'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved'] == replay['resolved_cases']
    parent = read(spec['parent_audit'])['totals']
    comparison = common_comparisons(results)
    assert comparison == replay['comparisons']
    for cohort in comparison:
        scoped = [r for r in results if r['slippage_bps']==cohort['slippage_bps'] and r['net_return'] is not None]
        assert cohort['common_resolved_cohorts'] == sum(n==3 for n in Counter(r['signal_date'] for r in scoped).values())
    stored = ROOT/spec['audit_data_directory']
    public = ROOT/spec['audit_report_directory']
    stored.mkdir(parents=True,exist_ok=False)
    public.mkdir(parents=True,exist_ok=False)
    with (stored/'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    pd.DataFrame(gaps).sort_values(['date','signal_date','model']).to_csv(public/'interruption_queue.csv',index=False,mode='x')
    out = public/'verification.json'
    write(out,dict(status='PASS_THREE_ISSUER_CASH_EVENTS_AND_6030_CASE_MERGE',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),totals=dict(totals),
        account_replays=len(new),newly_resolved_cases=totals['resolved']-parent['resolved'],
        checked_claims=checks,primary_changes=primary,comparisons=comparison,
        qualified_win_rate=None,actual_broker_reconciled=False))
    print(out,dict(totals),primary)


if __name__ == '__main__':
    run(sys.argv[1])
