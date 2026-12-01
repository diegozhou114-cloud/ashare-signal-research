"""Collect corroboration for missing histories on the first day of an SSE halt."""
from datetime import date, datetime, timedelta, timezone
import re

import requests
from pypdf.errors import PdfReadError

from asr_eastmoney_pairs_v78 import utcnow, write_json
from asr_signal_audit_v87 import ROOT, clock, path, read, sha
from research.verify_daily_issuer_halt import collect as collect_market
from research.verify_sse_opening_halt import NOTICE_URL, verify_opening_halt


def archive(url, params, wire, receipt):
    started = utcnow()
    response = requests.get(url, params=params, timeout=(3, 5), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f'HTTP {response.status_code} for issuer halt evidence')
    with wire.open('xb') as output:
        output.write(response.content)
    write_json(receipt, dict(url=url, params=params, final_url=response.url, file=str(wire.relative_to(ROOT)),
                             status=response.status_code, sha256=sha(wire), started_at=started,
                             finished_at=utcnow()))


def collect(day, registration, rows, missing, directory):
    compact_day = day.replace('-', '')
    symbols = sorted({
        'sh' + row['productCode'] for row in rows
        if 'sh' + row['productCode'] in missing and re.fullmatch(r'60[0135][0-9]{3}', row['productCode'])
        and row['controlType'] == 'TR' and row['type'] == 'LXTP'
        and row['startStopDate'] == compact_day and not row['endStopDate']
    })
    if not symbols:
        return [], {}
    root = path(directory)
    market = root / 'vendor_market' / 'receipt.json'
    try:
        if not market.is_file():
            market = collect_market(day, market.parent)
    except (OSError, ValueError, requests.RequestException) as error:
        print('Opening halt market supplement unavailable:', str(error), flush=True)
        return [], {}

    begin = (date.fromisoformat(day) - timedelta(days=11)).isoformat()
    registered = clock(registration, day)
    accepted, evidence = [], {}
    for symbol in symbols:
        target = root / symbol
        target.mkdir(parents=True, exist_ok=True)
        try:
            raw, notice_receipt = target / 'notices.json', target / 'notices.receipt.json'
            if not notice_receipt.is_file():
                params = dict(sr=-1, page_size=50, page_index=1, ann_type='A', stock_list=symbol[2:],
                              f_node=0, s_node=0, begin_time=begin, end_time=day, client_source='web')
                archive(NOTICE_URL, params, raw, notice_receipt)
            index = read(raw)
            notice, = [row['art_code'] for row in index['data']['list']
                       if row['notice_date'][:10] == day and '停牌' in row['title']]
            if not re.fullmatch(r'AN[0-9]+', notice):
                raise ValueError('Invalid issuer announcement identifier')
            pdf_receipt = target / (notice + '.json')
            if not pdf_receipt.is_file():
                pdf_url = f'https://pdf.dfcfw.com/pdf/H2_{notice}_1.pdf'
                archive(pdf_url, None, target / (notice + '.bin'), pdf_receipt)
            proof = dict(symbol=symbol, notice_id=notice,
                         notice_receipt=str(notice_receipt.relative_to(ROOT)),
                         pdf_receipt=str(pdf_receipt.relative_to(ROOT)),
                         market_receipt=str(market.relative_to(ROOT)))
            checked = {}
            verify_opening_halt(proof, rows, day, registered, datetime.now(timezone.utc), checked)
            accepted.append(proof)
            evidence.update(checked)
        except (OSError, ValueError, KeyError, TypeError, IndexError, PdfReadError,
                requests.RequestException) as error:
            print(f'Opening halt unverified for {symbol}: {error}', flush=True)
    return accepted, evidence
