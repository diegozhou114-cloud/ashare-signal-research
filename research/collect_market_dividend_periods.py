"""Archive all published dividend rows for each registered report period."""
from datetime import date
import sys

import requests

from asr_current_context_v80 import ContextHTTP
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


HOST = 'datacenter-web.eastmoney.com'
URL = 'https://' + HOST + '/api/data/v1/get'
PAGE_SIZE = 500


def collect_period(session, period, maximum_pages):
    query = dict(reportName='RPT_SHAREBONUS_DET', columns='ALL', source='WEB', client='WEB',
                 sortColumns='PLAN_NOTICE_DATE', sortTypes='-1', pageSize=str(PAGE_SIZE),
                 filter=f"(REPORT_DATE='{period}')")

    def page(number):
        result = session.get(URL, params=dict(query, pageNumber=str(number))).json()
        if not result['success']:
            raise ValueError('Eastmoney did not return a dividend table')
        return result['result']

    first = page(1)
    count, pages = first['count'], first['pages']
    if not 0 < count or pages != (count + PAGE_SIZE - 1) // PAGE_SIZE or pages > maximum_pages:
        raise ValueError('Invalid or oversized dividend pagination')
    rows = []
    for number in range(1, pages + 1):
        batch = first if number == 1 else page(number)
        if (batch['count'], batch['pages']) != (count, pages):
            raise ValueError('Dividend source changed across pages')
        rows.extend(batch['data'])
    if len(rows) != count or any(str(row['REPORT_DATE'])[:10] != period for row in rows):
        raise ValueError('Incomplete or wrong-period dividend response')
    # The source may include more than one distinct plan for the same issuer.
    if len({tuple(sorted(row.items())) for row in rows}) != count:
        raise ValueError('Duplicate dividend rows across pages')
    return rows, pages


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    periods = spec['periods']
    assert periods == sorted(set(periods))
    assert all(date.fromisoformat(day).isoformat() == day and day[5:] in ('06-30', '12-31') for day in periods)
    output = ROOT / spec['data_directory']
    output.mkdir(parents=True, exist_ok=False)
    records, stopped = [], None
    budget = len(periods) * spec['maximum_pages_per_period']
    with requests.Session() as session, ContextHTTP(output / 'http', HOST, budget) as http:
        for period in periods:
            try:
                rows, pages = collect_period(session, period, spec['maximum_pages_per_period'])
                target = output / (period + '.json')
                write(target, rows)
                records.append(dict(period=period, rows=len(rows), pages=pages,
                                    file=str(target.relative_to(ROOT)), sha256=sha(target)))
                print(period, len(rows), pages, flush=True)
            except (requests.RequestException, ValueError, KeyError, TypeError) as error:
                stopped = dict(period=period, error_type=type(error).__name__, error=str(error))
                break
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True)
    write(report, dict(status='COMPLETE_PUBLIC_REPORT_PERIODS' if stopped is None else 'PARTIAL_PUBLIC_REPORT_PERIODS',
                       checked_at=utcnow(), protocol_sha256=sha(protocol), periods=records,
                       requests=len(http.rows), stopped=stopped, issuer_settlement_terms_verified=False))
    print(report)


if __name__ == '__main__':
    run(sys.argv[1])
