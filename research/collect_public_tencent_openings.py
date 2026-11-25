"""Fetch Tencent opening quotes for a prior public main-board roster."""
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import re
import sys

import requests

from asr_current_context_v80 import ContextHTTP
from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_v53 import LOCAL, main_board
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


HOST = 'qt.gtimg.cn'
BASE_URL = 'https://' + HOST + '/q='
BATCH_SIZE = 60
BENCHMARK = 'sh000300'


def quote_rows(body, requested, day, received_at):
    quotes, seen = {}, set()
    for line in body.decode('gbk').splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r'v_((?:sh|sz)[0-9]{6})="([^"]*)";', line.strip())
        if not match or match[1] not in requested or match[1] in seen:
            raise ValueError('Unexpected or duplicate Tencent quote identity')
        symbol, fields = match[1], match[2].split('~')
        seen.add(symbol)
        if len(fields) <= 30:
            continue
        if fields[2] != symbol[2:]:
            raise ValueError('Tencent security code differs from quote envelope')
        try:
            clock = datetime.strptime(fields[30], '%Y%m%d%H%M%S').replace(tzinfo=LOCAL)
            price, volume = Decimal(fields[5]), Decimal(fields[6])
        except (ValueError, InvalidOperation):
            continue
        if (clock.date().isoformat() == day and time(9, 30) <= clock.time() <= time(15, 2)
                and clock <= received_at and price.is_finite() and volume.is_finite() and price > 0 and volume > 0):
            quotes[symbol] = dict(open=str(price), clock=clock.isoformat())
    return quotes


def roster(spec):
    source = read(spec['previous_audit'])
    assert source['current_universe_sha256'] == sha(source['current_universe'])
    symbols = [row['symbol'] for row in read(source['current_universe']) if main_board(row['symbol'])]
    assert len(symbols) >= 3000 and len(symbols) == len(set(symbols))
    return [BENCHMARK, *sorted(symbols)]


def collect(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    day = spec['day']
    now = datetime.now(LOCAL)
    assert now.date().isoformat() == day and time(9, 30) < now.time() < time(15)
    symbols = roster(spec)
    output = ROOT / spec['data_directory']
    output.mkdir(parents=True)
    quotes, errors = {}, []
    with requests.Session() as session, ContextHTTP(output / 'http', HOST,
                                                  (len(symbols)+BATCH_SIZE-1)//BATCH_SIZE) as http:
        session.trust_env = False
        for offset in range(0, len(symbols), BATCH_SIZE):
            batch = symbols[offset:offset+BATCH_SIZE]
            try:
                response = session.get(BASE_URL + ','.join(batch))
                receipt = http.rows[-1]
                assert parsedate_to_datetime(receipt['http_date']).astimezone(LOCAL).date().isoformat() == day
                quotes.update(quote_rows(response.content, batch, day, datetime.fromisoformat(receipt['finished_at'])))
            except (requests.RequestException, ValueError) as error:
                errors.append(dict(offset=offset, error=str(error)))
                if 'ACCESS_RESTRICTED' in str(error):
                    break
    target = output / 'quotes.json'
    write(target, quotes)
    write(output / 'result.json', dict(day=day, checked_at=utcnow(), protocol_sha256=sha(protocol),
        requested=len(symbols), known=len(quotes), active_benchmark=BENCHMARK in quotes,
        bars_file=str(target.relative_to(ROOT)), bars_sha256=sha(target), bad_batches=errors, requests=len(http.rows)))
    print(len(quotes), '/', len(symbols), 'quotes; unavailable batches', len(errors), flush=True)


if __name__ == '__main__':
    collect(sys.argv[1])
