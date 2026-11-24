"""Verify the frozen replay's path through each confirmed record close."""
import gzip
import json
import sys

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from replay_archived_record_dates_v267 import eligible_cases
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write
from run_rights_replay_v113 import rows


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    report = ROOT / spec['report_directory']
    folder = ROOT / spec['audit_report_directory']
    audit = read(folder / 'verification.json')
    assert audit['protocol_sha256'] == sha(protocol)
    summary = read(report / 'summary.json')
    for file, digest in summary['output_sha256'].items():
        assert sha(file) == digest, file
    eligible = eligible_cases(spec, read(spec['source_terms'])['accepted_events'])
    assert set(eligible) == set(map(tuple, spec['eligible_cases']))
    with gzip.open(ROOT / spec['data_directory'] / 'cases.jsonl.gz', 'rt') as stream:
        details = {key(item['result']): item for item in map(json.loads, stream)}
    checked = []
    for old, parent, *_ in current_cases(spec):
        identity = key(parent['result'])
        if identity not in eligible:
            assert identity not in details or details[identity]['original_economic_trace_unchanged']
            continue
        event = eligible[identity]
        item = details[identity]
        new, result = item['replay_detail'], item['result']
        date, symbol = event['record_date'], event['symbol']
        for column in ('orders', 'equity'):
            assert rows([r for r in old[column] if r['date'] <= date]) == rows(
                [r for r in new[column] if r['date'] <= date])
        assert [r for r in old['simulated_journal'] if r['date'] <= date] == [
            r for r in new['simulated_journal'] if r['date'] <= date]
        assert all((c['event']['symbol'], c['event']['record_date']) != (symbol, date) for c in new['claims'])
        checked.append(dict(identity=identity, symbol=symbol, record_date=date,
                            net_pnl_cny=result['net_pnl_cny'], remaining_interruption=result['first_interruption']))
    assert len(checked) == len(eligible)
    assert sum(case['net_pnl_cny'] is not None for case in checked) == audit['newly_resolved_cases']
    out = folder / 'record_date_checks.json'
    write(out, dict(status='PASS_INDEPENDENT_RECORD_CLOSE_CONTROLS', checked_at=utcnow(),
        audit_sha256=sha(folder / 'verification.json'), date_proof_sha256=sha(spec['source_terms']),
        cases=checked, qualified_win_rate=None))
    print(out)


if __name__ == '__main__':
    verify(sys.argv[1])
