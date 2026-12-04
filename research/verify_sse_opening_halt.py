"""Corroborate a first-day SSE continuous halt with the issuer's opening clause."""
from datetime import date
import re
import unicodedata

from pypdf import PdfReader

from asr_signal_audit_v87 import add, clock, read, require
from research.verify_daily_issuer_halt import URL as MARKET_URL, parameters as market_parameters


NOTICE_URL = 'https://np-anotice-stock.eastmoney.com/api/security/ann'


def verify_opening_halt(proof, rows, day, registration, now, evidence):
    symbol = proof['symbol']
    require(re.fullmatch(r'sh60[0135][0-9]{3}', symbol), 'Invalid Shanghai main-board symbol')
    code = symbol[2:]
    row, = [r for r in rows if r['productCode'] == code and r['controlType'] == 'TR']
    require(row['type'] == 'LXTP' and row['startStopDate'] == day.replace('-', '')
            and not row['endStopDate'], 'No same-day open-ended SSE halt')

    notice_path = add(evidence, proof['notice_receipt'])
    receipt = read(notice_path)
    params = receipt['params']
    require(receipt['url'] == NOTICE_URL and receipt['status'] == 200
            and params['stock_list'] == code and params['end_time'] == day
            and params['begin_time'] <= day and params['ann_type'] == 'A'
            and params['page_index'] == 1 and params['f_node'] == params['s_node'] == 0,
            'Wrong issuer notice request')
    started = clock(receipt['started_at'], day, registration, now)
    checked = clock(receipt['finished_at'], day, started, now)
    index = read(add(evidence, notice_path.with_name('notices.json'), receipt['sha256']))
    directory = index['data']
    notices = directory['list']
    require(index['success'] and directory['page_index'] == 1
            and directory['total_hits'] == len(notices) <= params['page_size']
            and all(any(c['stock_code'] == code for c in n['codes']) for n in notices),
            'Incomplete or mismatched issuer notice directory')
    notice_id = proof['notice_id']
    halt_notice, = [n for n in notices if n['art_code'] == notice_id]
    require(re.fullmatch(r'AN[0-9]+', notice_id) and halt_notice['notice_date'][:10] <= day
            and '停牌' in halt_notice['title']
            and not any(n['art_code'] != notice_id and n['notice_date'] >= halt_notice['notice_date']
                        and any(word in n['title'] for word in ('停牌', '复牌', '更正', '澄清')) for n in notices),
            'Missing halt notice or unresolved later issuer notice')

    pdf = read(add(evidence, proof['pdf_receipt']))
    original = f'https://pdf.dfcfw.com/pdf/H2_{notice_id}_1.pdf'
    require(pdf['url'] == pdf['final_url'] == original and pdf['status'] == 200,
            'Issuer PDF does not match the notice directory')
    started = clock(pdf['started_at'], day, checked, now)
    clock(pdf['finished_at'], day, started, now)
    cover = PdfReader(add(evidence, pdf['file'], pdf['sha256'])).pages[0].extract_text()
    cover = ''.join(unicodedata.normalize('NFKC', cover).split())
    session = date.fromisoformat(day)
    calendar_day = f'{session.year}年{session.month}月{session.day}日'
    clause = rf'(?:本公司股票将于{calendar_day}(?:\(星期[一二三四五六日]\))?开市起停牌,自披露核查公告后复牌。|公司A股股票将自{calendar_day}(?:\(即[^)]+\))?开市时起连续停牌)'
    require('证券代码:' + code + '证券简称:' + row['productName'] in cover and re.search(clause, cover),
            'Issuer original lacks an affirmative halt from the opening')

    market_path = add(evidence, proof['market_receipt'])
    market = read(market_path)
    require(market['day'] == day and market['url'] == MARKET_URL
            and market['params'] == market_parameters(day) and market['http_status'] == 200,
            'Wrong market-wide halt supplement')
    started = clock(market['started_at'], day, registration, now)
    clock(market['finished_at'], day, started, now)
    data = read(add(evidence, market_path.with_name('response.json'), market['source_sha256']))
    page = data['result']
    require(data['success'] and page['pages'] == 1 and page['count'] == len(page['data']),
            'Incomplete market halt table')
    source, = [r for r in page['data'] if r['SECUCODE'] == code + '.SH']
    require(source['SUSPEND_START_TIME'] == day + ' 09:30:00' and not source['SUSPEND_END_TIME']
            and source['SUSPEND_EXPIRE'] == '连续停牌', 'No matching opening halt in the market report')
    return row
