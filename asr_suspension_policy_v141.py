"""Prospective exclusions corroborated by a fresh, explicitly closed vendor interval.

This extends announced-suspension research eligibility. It does not certify
historical PIT, exchange execution status, or an actual fill.
"""
import re
from unittest.mock import patch

import asr_suspension_policy_v125 as primary

ROOT, read, checked, committed, stamp = primary.ROOT, primary.read, primary.checked, primary.committed, primary.stamp
BASIS = 'PRIMARY_START_AND_CURRENT_CLOSED_VENDOR_INTERVAL'


def closed_interval(fact, review, spec):
    inputs, day = review['input_sha256'], spec['day']
    reference = fact['closed_vendor_interval']
    protocol, collection = reference['protocol'], reference['collection']
    for name in (protocol, collection):
        if name not in inputs:
            raise ValueError('Unbound closed-interval source')
        committed(ROOT / name)
    plan, report = read(protocol), read(collection)
    receipt = report['receipt']
    expected = dict(sortColumns='SUSPEND_START_DATE', sortTypes='-1', pageSize='500', pageNumber='1',
                    reportName='RPT_CUSTOM_SUSPEND_DATA_INTERFACE', columns='ALL', source='WEB', client='WEB',
                    filter='(MARKET="全部")(DATETIME=\'' + day + '\')')
    if (plan['day'] != day or plan['url'] != 'https://datacenter-web.eastmoney.com/api/data/v1/get'
        or plan['params'] != expected or report['protocol_sha256'] != inputs[protocol]
        or report['worker'].get('returncode') != 0 or report['maximum_http_requests'] != 1
        or report['actual_http_requests'] != 1 or not receipt['ok'] or receipt['http_status'] != 200
        or receipt['url'] != plan['url'] or receipt['params'] != expected
        or receipt['retries'] != 0 or receipt['redirects_followed'] != 0):
        raise ValueError('Invalid exact-day bounded suspension source')
    observed = primary.after_close(receipt['finished_at'], day)
    collected = primary.after_close(report['collected_at'], day)
    reviewed, cutoff = stamp(review['reviewed_at']), stamp(spec['registered_at'])
    if not stamp(plan['registered_at']) <= stamp(receipt['started_at']) <= observed <= collected <= reviewed <= cutoff:
        raise ValueError('Closed-interval evidence clock order')
    if (cutoff - observed).total_seconds() > 600:
        raise ValueError('Stale closed-interval observation')
    directory = plan['data_directory']
    for name in (receipt['file'], directory + '/receipt.json', directory + '/request.json'):
        if name not in inputs:
            raise ValueError('Missing original closed-interval bytes')
    if inputs[receipt['file']] != receipt['sha256'] or read(directory + '/receipt.json') != receipt:
        raise ValueError('Closed-interval receipt differs from original')
    request = read(directory + '/request.json')
    if any(request[k] != receipt[k] for k in ('url', 'params', 'started_at', 'retries', 'redirects_followed')):
        raise ValueError('Closed-interval original request mismatch')
    payload = read(receipt['file'])
    result = payload['result']; rows = result['data']
    if (payload['success'] is not True or result['pages'] != 1 or type(result['count']) is not int
        or not 0 < result['count'] <= 500 or len(rows) != result['count'] or receipt['rows'] != len(rows)
        or len({r['SECUCODE'] for r in rows}) != len(rows)):
        raise ValueError('Incomplete/duplicated suspension table')
    code = fact['symbol'][2:]
    identity = code + ('.SH' if fact['symbol'].startswith('sh') else '.SZ')
    matches = [r for r in rows if r['SECUCODE'] == identity]
    if len(matches) != 1 or matches[0]['SECURITY_CODE'] != code:
        raise ValueError('Missing/wrong closed-interval identity')
    row = matches[0]
    first, through = fact['first_suspended_session'], fact['through_session']
    # Never substitute PREDICT_RESUME_DATE or a null end for a closed interval.
    if (row['SUSPEND_START_DATE'] != first + ' 00:00:00'
        or row['SUSPEND_START_TIME'] != first + ' 09:30:00'
        or row['SUSPEND_END_TIME'] != day + ' 15:00:00' or through != day
        or row['SUSPEND_EXPIRE'] != '连续停牌'
        or row['TRADE_MARKET'] != ('上交所主板' if identity.endswith('.SH') else '深交所主板')):
        raise ValueError('No explicit closed interval through the completed session')
    y, m, d = map(int, first.split('-'))
    start = rf'自{y}年{m}月{d}日(?:（[^）]*）)?开市(?:时)?起(?:开始)?停牌'
    if not any(re.search(start, ''.join(ref['quote'].split())) for ref in fact['primary_refs']):
        raise ValueError('Primary original does not bind the stated suspension start')
    return row


def required_sessions(manifest_path, spec, symbols, sessions):
    review = read(manifest_path)
    # The frozen primary validator still checks all input hashes, original PDF
    # quotes, complete fresh catalogs, available-time order and the whole pool.
    with patch.object(primary, 'BASES', primary.BASES | {BASIS}):
        required = primary.required_sessions(manifest_path, spec, symbols, sessions)
    for fact in review['records']:
        if fact['basis'] == BASIS:
            closed_interval(fact, review, spec)
    return required
