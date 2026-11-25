"""Archive the official SSE whole-market suspension directory for one session."""
from datetime import datetime, timezone
import json
import re
import sys

import requests

from asr_forward_v53 import current_session
from asr_signal_audit_v87 import committed
from research.collect_sse_stock_suspensions import REFERER, URL
from run_cash_conservation_v139 import ROOT, read, sha, write


PAGE_SIZE = 25


def parameters(day, page):
    day = day.replace('-', '')
    return {'isPagination':'true','pageHelp.pageSize':str(PAGE_SIZE),'pageHelp.pageNo':str(page),
            'sqlId':'GW_PL_JYTS_TFPXX','productCode':'','keyWords':'',
            'startStopDate':day,'endStopDate':day,'callback':'asrSuspension'}


def parse_page(payload, page_number):
    body = json.loads(payload)
    rows, page = body['result'], body['pageHelp']
    if body.get('actionErrors') or body.get('fieldErrors') or rows != page['data']:
        raise ValueError('Inconsistent official SSE directory')
    total = page['total']
    if total == 0 and rows is None:
        rows = []
    if (type(total) is not int or total < 0 or str(page['pageNo']) != str(page_number)
            or not isinstance(rows, list) or len(rows) != min(PAGE_SIZE, max(0,total-(page_number-1)*PAGE_SIZE))):
        raise ValueError('Incomplete SSE market-wide page')
    if any(not re.fullmatch(r'[0-9]{6}', row['productCode']) for row in rows):
        raise ValueError('Invalid SSE product identity')
    return total, rows


def whole_day_halts(rows, day):
    date = day.replace('-', '')
    matches = {}
    for row in rows:
        code = row['productCode']
        if not re.fullmatch(r'60[0135][0-9]{3}', code) or row['controlType'] != 'TR':
            continue
        started, ended = row['startStopDate'], row['endStopDate']
        single = row['type'] == 'LSTP' and row['stopTime'] == 'WH' and started == ended == date
        long = row['type'] == 'LXTP' and started < date and not ended
        if single or long:
            symbol = 'sh' + code
            if symbol in matches:
                raise ValueError('Conflicting SSE whole-day halt records')
            matches[symbol] = row
    return matches


def collect(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    day = spec['day']
    current_session(day, datetime.now(timezone.utc))
    output = ROOT / spec['data_directory']
    output.mkdir(parents=True)
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    rows, receipts, expected = [], [], None
    with requests.Session() as session:
        for number in range(1, spec['maximum_pages']+1):
            query = parameters(day, number)
            start = datetime.now(timezone.utc).isoformat()
            response = session.get(URL, params=query, headers={'Referer':REFERER,'User-Agent':'Mozilla/5.0'},
                                   timeout=(3,8), allow_redirects=False)
            end = datetime.now(timezone.utc).isoformat()
            if response.status_code != 200:
                raise ValueError(f'SSE response status {response.status_code}')
            raw = output / f'{number:02d}.json'
            with raw.open('xb') as handle:
                handle.write(response.content)
            total, stocks = parse_page(response.content, number)
            if expected is None:
                expected = total
            if total != expected:
                raise ValueError('SSE directory changed between pages')
            rows.extend(stocks)
            receipts.append(dict(page=number, params=query, url=URL, started_at=start, finished_at=end,
                http_status=response.status_code, source_file=str(raw.relative_to(ROOT)), source_sha256=sha(raw)))
            if len(rows) == expected:
                break
    if len(rows) != expected:
        raise ValueError('Incomplete bounded SSE market-wide capture')
    write(report, dict(status='COMPLETE_OFFICIAL_SSE_DAILY_DIRECTORY', day=day, protocol_sha256=sha(protocol),
                       rows=rows, pages=receipts, whole_day_main_board_count=len(whole_day_halts(rows,day))))
    print(len(rows), 'official SSE rows', flush=True)


if __name__ == '__main__':
    collect(sys.argv[1])
