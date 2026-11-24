"""Archive public market-wide quote downloads without any stock selection input."""
import argparse
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import requests

from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json
from asr_forward_v53 import LOCAL


def worker(provider, directory):
    import akshare as ak

    fetch = {'eastmoney': ak.stock_zh_a_spot_em, 'sina': ak.stock_zh_a_spot}[provider]
    receipts = []
    with requests.Session() as session:
        session.trust_env = False

        def get(url, **kwargs):
            if len(receipts) >= 90:
                raise ValueError('Market snapshot page limit exceeded')
            # The Sina SDK's market-wide endpoint is also accessible over HTTPS.
            url = url.replace('http://vip.stock.finance.sina.com.cn/', 'https://vip.stock.finance.sina.com.cn/')
            kwargs.update(timeout=(3, 5), allow_redirects=False)
            started = utcnow()
            response = session.get(url, **kwargs)
            response.raise_for_status()
            if response.status_code != 200 or len(response.content) > 2 * 1024 * 1024:
                raise ValueError('Unexpected public snapshot response')
            file = directory / f'{len(receipts):03}.bin'
            with file.open('xb') as stream:
                stream.write(response.content)
            receipt = dict(url=response.url, started=started, received_at=utcnow(),
                           http_date=response.headers.get('Date'), sha256=sha(file), file=file.name)
            receipts.append(receipt)
            write_json(file.with_suffix('.json'), receipt)
            return response

        with (patch.object(requests, 'get', side_effect=get),
              patch('akshare.utils.func.request_with_retry', side_effect=get)):
            data = fetch()
    if not receipts or len(data) < 3000 or not data['代码'].is_unique:
        raise ValueError('Incomplete market-wide identity table')
    table = directory / 'quotes.parquet'
    data.to_parquet(table, index=False)
    write_json(directory / 'result.json', dict(ok=True, provider=provider, rows=len(data),
        day=datetime.now(LOCAL).date().isoformat(), bars_sha256=sha(table), requests=len(receipts)))


def collect(directory, providers):
    directory.mkdir(parents=True)
    for provider in providers:
        target = directory / provider
        target.mkdir()
        with (target / 'worker.log').open('x') as log:
            process = subprocess.Popen([sys.executable, __file__, str(target), '--worker', provider],
                                       stdout=log, stderr=log)
            finished = bounded_wait(process, 110)
        print(provider, 'completed' if (target / 'result.json').exists() else
              'worker failed' if finished else 'hard deadline', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--provider', action='append', choices=['eastmoney', 'sina'])
    parser.add_argument('--worker', choices=['eastmoney', 'sina'], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker, args.output)
    else:
        collect(args.output, args.provider or ('eastmoney', 'sina'))
