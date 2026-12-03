"""Verify a published whole-day issuer halt against the public market status table."""
from datetime import datetime
import re
import unicodedata

import requests
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import add, clock, committed, path, read, require, sha
from run_cash_conservation_v139 import write


URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'


def parameters(day):
    return dict(sortColumns='SUSPEND_START_DATE',sortTypes='-1',pageSize='500',pageNumber='1',
        reportName='RPT_CUSTOM_SUSPEND_DATA_INTERFACE',columns='ALL',source='WEB',client='WEB',
        filter=f'(MARKET="全部")(DATETIME=\'{day}\')')


def collect(day, directory):
    root = path(directory)
    root.mkdir(parents=True)
    started = utcnow()
    response = requests.get(URL, params=parameters(day), timeout=(3,5), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError('Unexpected market suspension response')
    raw = root/'response.json'
    with raw.open('xb') as out:
        out.write(response.content)
    receipt = root/'receipt.json'
    write(receipt,dict(day=day,url=URL,params=parameters(day),started_at=started,
        finished_at=utcnow(),http_status=response.status_code,source_sha256=sha(raw)))
    return receipt


def verify(protocol, market_receipt, day, registered, now, evidence):
    committed(protocol)
    spec = read(add(evidence,protocol))
    require(spec['day'] == day, 'Wrong issuer halt date')
    for file, digest in spec['frozen_sha256'].items():
        add(evidence,file,digest)
    collection = read(spec['collection'])
    catalogue = collection['catalogue']
    require(catalogue['data']['stock']=='' and catalogue['status']==200, 'Expected public market catalogue')
    raw_index = read(add(evidence,catalogue['file'],catalogue['sha256']))
    docs = collection['documents']
    require(len(docs)==raw_index['totalAnnouncement']==len(raw_index['announcements']), 'Incomplete notice catalogue')
    symbol, document = spec['symbol'], spec['notice_id']
    require(re.fullmatch(r'sz00[0123][0-9]{3}',symbol), 'Invalid Shenzhen main-board symbol')
    row, = [r for r in docs if r['identifier']==document and r['code']==symbol[2:]]
    item, = [r for r in raw_index['announcements'] if r['announcementId']==document and r['secCode']==symbol[2:]]
    receipt = row['response']
    require(receipt['url']==receipt['final_url']=='https://static.cninfo.com.cn/'+item['adjunctUrl']
            and receipt['status']==200, 'Issuer document does not match archive')
    primary = add(evidence,receipt['file'],receipt['sha256'])
    cover = ''.join(unicodedata.normalize('NFKC',PdfReader(primary).pages[0].extract_text()).split())
    require(re.search(r'证券代码:'+symbol[2:]+r'证券简称:'+re.escape(spec['stock_name']),cover),
            'Wrong issuer in the published notice')
    full_day, = re.finditer(spec['halt_clause'],cover)
    observed = datetime.fromisoformat(day)
    require(f'{observed.year}年{observed.month}月{observed.day}日' in full_day[0]
            and re.search(r'开市起停牌(?:一天|1天)', full_day[0]),
            'Publication lacks exact whole-day halt')
    market_path = add(evidence,market_receipt)
    market = read(market_path)
    require(market['day']==day and market['url']==URL and market['params']==parameters(day)
            and market['http_status']==200, 'Wrong market-wide halt supplement')
    started = clock(market['started_at'],day,registered,now)
    clock(market['finished_at'],day,started,now)
    data = read(add(evidence,market_path.with_name('response.json'),market['source_sha256']))
    page = data['result']
    require(data['success'] and page['pages']==1 and page['count']==len(page['data']), 'Incomplete market halt table')
    source, = [r for r in page['data'] if r['SECUCODE']==symbol[2:]+'.SZ']
    require(source['SUSPEND_START_TIME']==day+' 09:30:00' and source['SUSPEND_END_TIME']==day+' 15:00:00'
            and source['SUSPEND_EXPIRE']=='停牌一天', 'No matching whole-day market report')
    return symbol, document
