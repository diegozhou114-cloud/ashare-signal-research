"""Audit issuer evidence, unchanged prefixes and share/cash conservation."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
import json
import sys

from pypdf import PdfReader

from asr_net_cohorts_v94 import common_comparisons
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write
from run_rights_replay_v113 import rows


def check_case(record, detail, prior, source, exposure):
    replay = record['replay_detail']
    result = record['result']
    assert detail['candidates'] == replay['candidates']
    assert record['earliest_possible_change_record_close'] == source['record_date']
    for name in ('orders', 'equity', 'simulated_journal'):
        left, right = ([row for row in trace[name] if row['date'] < source['record_date']]
                       for trace in (detail, replay))
        assert rows(left) == rows(right), name
    before = [row for row in replay['orders'] if row['symbol'] == source['symbol']
              and row['date'] <= source['record_date']]
    bought, = [row for row in before if row['side'] == 'buy' and row['filled_qty']]
    assert bought['filled_qty'] == exposure['record_close_shares']
    expected = Decimal(source['transfer_per_share']) * bought['filled_qty']
    assert expected == exposure['projected_new_shares']
    credit, = [row for row in replay['simulated_journal']
               if row['kind'] == 'SIMULATED_PURE_TRANSFER_CREDIT']
    assert credit['date'] == credit['listing_date'] == source['first_listing_date']
    assert credit['quantity'] == expected and credit['original_qty'] == bought['filled_qty']
    assert credit['economic_batch_id'] == bought['batch_id']
    assert Decimal(credit['cash_delta']) == 0 and credit['actual_broker_credit_time'] is None
    assert credit['earliest_simulated_sale_date'] == source['calendar']['scheduled_h5_exit']
    assert not any(claim['event']['event_id'] == credit['event_id'] for claim in replay['claims'])
    sales = [row for row in replay['orders'] if row['batch_id'] == bought['batch_id']
             and row['side'] == 'sell' and row['filled_qty']]
    if sales:
        sale, = sales
        assert sale['filled_qty'] == bought['filled_qty'] + expected
        assert sale['date'] >= credit['earliest_simulated_sale_date']
        assert Decimal(sale['price']) == Decimal(str(source['planned_exit_open_cny'])) * (
            1 - Decimal(result['slippage_bps']) / 10000)
    if result['net_return'] is not None:
        assert prior['net_return'] is None and sales and result['end_physical_shares'] == 0
        pnl = Decimal(result['end_cash_cny']) - 200000
        assert sum(Decimal(batch['net_pnl_cny']) for batch in replay['batches']) == pnl
        assert Decimal(result['net_pnl_cny']) == pnl
        assert result['sleeve_positive'] == (pnl > 0)
    return dict(model=result['model'], slippage_bps=result['slippage_bps'], credited_shares=int(expected),
                sold_shares=sum(row['filled_qty'] for row in sales), net_pnl_cny=result['net_pnl_cny'],
                remaining_interruption=result['first_interruption'])


def run(protocol):
    spec = read(protocol)
    for path, expected in spec['frozen_sha256'].items():
        assert sha(path) == expected, path
    report = ROOT / spec['report_directory']
    source = read(spec['source_terms'])
    for ref in source['field_evidence'].values():
        assert sha(ref['source_file']) == ref['source_sha256']
        text = PdfReader(ROOT/ref['source_file']).pages[ref['page']-1].extract_text()
        assert text[ref['start']:ref['end']] == ref['quote']
    exposures = {key(row): row for row in source['positions']}
    cases = {}
    with gzip.open(ROOT/spec['data_directory']/'cases.jsonl.gz', 'rt') as stream:
        for line in stream:
            record = json.loads(line)
            ident = key(record['result'])
            assert ident not in cases
            cases[ident] = record, hashlib.sha256(line.encode()).hexdigest()
    assert len(cases) == spec['expected_replays'] == 9
    assert set(exposures) <= set(cases)
    merged, checks = [], []
    for detail, row, digest, parent_sha, kind in current_cases(spec):
        prior = row['result']
        ident = key(prior)
        result = prior
        if ident in cases:
            record, new_digest = cases[ident]
            result = record['result']
            assert (record['parent_classification_line_sha256'], record['prior_economic_case_line_sha256'],
                    record['prior_economic_source_kind']) == (parent_sha, digest, kind)
            if ident in exposures:
                assert not record['original_economic_trace_unchanged']
                checks.append(check_case(record, detail, prior, source, exposures[ident]))
            else:
                assert result == prior and record['original_economic_trace_unchanged']
            if prior['net_return'] is not None:
                assert result == prior
            digest, kind = new_digest, 'v186'
        merged.append(dict(result=result, economic_source_kind=kind, economic_case_line_sha256=digest))
    results = [row['result'] for row in merged]
    assert len(results) == 6030 and len(checks) == len(exposures) == 6
    assert results == read(report/'case_results.json')
    totals = Counter('resolved' if r['net_return'] is not None else
                     'immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else
                     'unresolved_mature' for r in results)
    parent_totals = read(spec['parent_audit'])['totals']
    newly_resolved = sum(check['net_pnl_cny'] is not None for check in checks)
    assert totals['resolved'] == parent_totals['resolved'] + newly_resolved
    assert totals['immature'] == parent_totals['immature']
    assert totals['unresolved_mature'] == parent_totals['unresolved_mature'] - newly_resolved
    audit_data = ROOT/spec['audit_data_directory']
    audit_data.mkdir(parents=True, exist_ok=False)
    with (audit_data/'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row, ensure_ascii=False, separators=(',', ':'))+'\n').encode())
    audit_report = ROOT/spec['audit_report_directory']
    audit_report.mkdir(parents=True, exist_ok=False)
    output = audit_report/'verification.json'
    write(output, dict(status='PASS_HUATAI_SHARE_TRANSFER_AND_6030_CASE_MERGE',
                       verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
                       totals=dict(totals), newly_resolved_cases=newly_resolved, event_checks=checks,
                       comparisons=common_comparisons(results), actual_broker_verified=False,
                       qualified_win_rate=None))
    print(output, dict(totals))


if __name__ == '__main__':
    run(sys.argv[1])
