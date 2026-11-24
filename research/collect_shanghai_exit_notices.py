"""Collect public notices for every delisting in the archived Shanghai roster."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import re
import sys

import pandas as pd
import requests

from asr_eastmoney_pairs_v78 import utcnow
from run_cash_conservation_v139 import ROOT, read, sha, write


DIRECTORY = re.compile(r'退市整理|终止上市|摘牌')
ORIGINAL = re.compile(r'finalpage/\d{4}-\d{2}-\d{2}/\d+\.PDF')
ENDPOINT = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
STOCK_MAP = 'data_research/asr_v12/http/stock_map__4fe433f8f52b.bin'


def collect_one(target, root):
    symbol, delisted, org = target
    code = symbol[2:]
    folder = root / symbol
    folder.mkdir()
    final = date.fromisoformat(delisted)
    start = final - timedelta(days=120)
    directories, originals = [], []
    result = dict(symbol=symbol, delisted=delisted, directories=directories,
                  documents=originals, complete=False)
    try:
        with requests.Session() as vendor:
            vendor.trust_env = False
            notices = {}
            for page in range(1, 7):
                parameters = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext',
                    plate='', stock=code + ',' + org, searchkey='', secid='', category='', trade='',
                    seDate=f'{start}~{final}', sortName='time', sortType='asc', isHLtitle='true')
                response = vendor.post(ENDPOINT, data=parameters, timeout=(3, 6), allow_redirects=False)
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError('Unexpected directory status')
                file = folder / f'page_{page}.bin'
                file.write_bytes(response.content)
                directories.append(dict(file=str(file.relative_to(ROOT)), sha256=sha(file), params=parameters))
                body = response.json()
                for row in body['announcements'] or []:
                    if row['secCode'] != code:
                        raise ValueError('Wrong security returned by directory')
                    if DIRECTORY.search(row['announcementTitle']):
                        notices[str(row['announcementId'])] = row
                if page * 30 >= body['totalAnnouncement']:
                    result['complete'] = True
                    break
            primary = [row for row in notices.values() if
                       '风险提示' not in row['announcementTitle'] or
                       '首日' in row['announcementTitle'] or '第一次' in row['announcementTitle']]
            if len(primary) > 12:
                result['complete'] = False
            for row in primary[:12]:
                tail = row['adjunctUrl']
                if not ORIGINAL.fullmatch(tail):
                    raise ValueError('Unexpected issuer PDF path')
                url = 'https://static.cninfo.com.cn/' + tail
                file = folder / (str(row['announcementId']) + '.pdf')
                with vendor.get(url, timeout=(3, 7), allow_redirects=False, stream=True) as response:
                    response.raise_for_status()
                    content = bytearray()
                    for chunk in response.iter_content(65536):
                        content.extend(chunk)
                        if len(content) > 8 * 1024 * 1024:
                            raise ValueError('Issuer PDF exceeded the response limit')
                    if response.status_code != 200 or not content.startswith(b'%PDF'):
                        raise ValueError('Unexpected issuer PDF response')
                file.write_bytes(content)
                originals.append(dict(title=row['announcementTitle'], url=url,
                                      file=str(file.relative_to(ROOT)), sha256=sha(file)))
    except (requests.RequestException, ValueError, KeyError) as error:
        result.update(complete=False, error=f'{type(error).__name__}: {error}')
    write(folder / 'result.json', result)
    return result


def run(directory):
    reference = read('reports_v3/reference_audit.json')
    evidence = reference['outputs']['security_master']
    master = ROOT / reference['cache_directory'] / evidence['file']
    assert sha(master) == evidence['sha256']
    stocks = pd.read_csv(master, dtype=str)
    public_pool = stocks[stocks.source_table.eq('sh_delisted_raw')
                         & stocks.delisting_date.between('2013-01-01', '2026-10-23')]
    assert public_pool.symbol.is_unique
    org = {row['code']:row['orgId'] for row in read(STOCK_MAP)['stockList'] if row['category'] == 'A股'}
    targets = [(row.symbol, row.delisting_date, org[row.symbol[2:]]) for row in public_pool.itertuples()]
    directory.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        receipts = list(pool.map(lambda target:collect_one(target, directory), targets))
    write(directory / 'summary.json', dict(checked_at=utcnow(), roster_sha256=sha(master),
          stock_map_sha256=sha(STOCK_MAP), records=receipts))
    print(len(receipts), sum(row['complete'] for row in receipts),
          sum(len(row['documents']) for row in receipts), flush=True)


if __name__ == '__main__':
    run(ROOT / Path(sys.argv[1]))
