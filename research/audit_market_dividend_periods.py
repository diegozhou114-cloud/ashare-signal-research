"""Verify raw dividend pages and match implemented rows to local settlement gaps."""
from collections import Counter, defaultdict
import gzip
import json
import sys

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from collect_market_dividend_periods import PAGE_SIZE, URL
from run_cash_conservation_v139 import ROOT, read, sha, write


def verify_collection(protocol):
    committed(protocol)
    spec = read(protocol)
    collection = read(spec['report'])
    assert collection['protocol_sha256'] == sha(protocol)
    assert collection['status'] == 'COMPLETE_PUBLIC_REPORT_PERIODS'
    assert [item['period'] for item in collection['periods']] == spec['periods']
    root = ROOT / spec['data_directory']
    number, events = 0, defaultdict(list)
    for item in collection['periods']:
        period, rows = item['period'], []
        assert item['pages'] == (item['rows'] + PAGE_SIZE - 1) // PAGE_SIZE
        for page in range(1, item['pages'] + 1):
            number += 1
            folder = root / 'http' / f'{number:02d}'
            receipt = read(folder / 'receipt.json')
            request = read(folder / 'request.json')
            params = request['params']
            assert receipt['ok'] and receipt['http_status'] == 200 and request['url'] == URL
            assert receipt['params'] == params and int(params['pageNumber']) == page
            assert params['filter'] == f"(REPORT_DATE='{period}')"
            assert params['reportName'] == 'RPT_SHAREBONUS_DET' and params['columns'] == 'ALL'
            raw = folder / 'response.bin'
            assert receipt['response_sha256'] == sha(raw)
            result = read(raw)['result']
            assert (result['pages'], result['count']) == (item['pages'], item['rows'])
            rows.extend(result['data'])
        assert rows == read(item['file']) and len(rows) == item['rows'] and sha(item['file']) == item['sha256']
        for row in rows:
            assert str(row['REPORT_DATE'])[:10] == period
            if row['ASSIGN_PROGRESS'] != '实施分配' or not row['EX_DIVIDEND_DATE']:
                continue
            code, exchange = row['SECUCODE'].split('.')
            assert code == row['SECURITY_CODE']
            key = exchange.lower() + code, row['EX_DIVIDEND_DATE'][:10]
            events[key].append(dict(period=period, record_date=str(row['EQUITY_RECORD_DATE'])[:10],
                                    notice_date=str(row['NOTICE_DATE'])[:10],
                                    gross_cny_per_ten=row['PRETAX_BONUS_RMB'], bonus_per_ten=row['BONUS_RATIO'],
                                    transfer_per_ten=row['IT_RATIO'], description=row['IMPL_PLAN_PROFILE']))
    assert number == collection['requests']
    return collection, events


def classify(ledger, events):
    gaps = Counter()
    total = 0
    reasons = {'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT', 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE'}
    with gzip.open(ROOT / ledger, 'rt') as stream:
        for line in stream:
            total += 1
            case = json.loads(line)['result']
            stop = case.get('first_interruption') or {}
            if case['net_return'] is None and stop.get('reason') in reasons:
                gaps[stop['symbol'], stop['ex_date'], stop.get('record_date'), stop['reason']] += 1
    assert total == 6030
    results = []
    for (symbol, ex_date, expected, reason), count in sorted(gaps.items(), key=lambda item: str(item[0])):
        matches = events.get((symbol, ex_date), [])
        records = {row['record_date'] for row in matches}
        status = ('MISSING_FROM_SOURCE' if not matches else 'CONFLICTING_SOURCE_ROWS' if len(matches) != 1
                  else 'MATCH_WITHOUT_PRIOR_DATE' if not expected else 'AGREES_WITH_LEDGER' if expected in records
                  else 'DIFFERS_FROM_LEDGER')
        results.append(dict(symbol=symbol, ex_date=ex_date, ledger_record_date=expected, reason=reason,
                            scenario_count=count, evidence_status=status, vendor_rows=matches))
    return results


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    collection, events = verify_collection(spec['collection_protocol'])
    results = classify(spec['parent_ledger'], events)
    write(ROOT / spec['report'], dict(status='AUDITED_PUBLIC_VENDOR_LEADS', checked_at=utcnow(),
        protocol_sha256=sha(protocol), public_periods=len(collection['periods']), public_requests=collection['requests'],
        public_rows=sum(r['rows'] for r in collection['periods']),
        by_evidence_status=dict(Counter(r['evidence_status'] for r in results)),
        results=results, issuer_settlement_terms_verified=False))


if __name__ == '__main__':
    run(sys.argv[1])
