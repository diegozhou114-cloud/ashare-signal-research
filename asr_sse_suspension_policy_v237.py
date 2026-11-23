"""Bind a current exchange suspension record to the original issuer evidence."""
from email.utils import parsedate_to_datetime
import re
from unittest.mock import patch

import asr_suspension_policy_v125 as primary
import asr_suspension_policy_v141 as legacy
from asr_eastmoney_pairs_v78 import sha
from research.collect_sse_stock_suspensions import URL, parameters, rows_from_response

ROOT = primary.ROOT
BASIS = 'PRIMARY_START_AND_CURRENT_SSE_ONGOING_STATUS'
REGISTRY = 'research/asr_v237_sse_suspension_adapter.json'


def checked_registry():
    primary.committed(ROOT/REGISTRY)
    rule = primary.read(REGISTRY)
    for name, digest in rule['frozen_sha256'].items():
        primary.committed(ROOT/name)
        primary.checked(name,digest)
    return sha(ROOT/REGISTRY)


def verify_exchange(fact, review, spec):
    day = spec['day']
    inputs = review['input_sha256']
    ref = fact['exchange_status']
    protocol, collection = ref['protocol'], ref['collection']
    for file in (protocol,collection):
        primary.committed(ROOT/file)
        primary.checked(file,inputs[file])
    plan, report = primary.read(protocol), primary.read(collection)
    task, = [entry for entry in plan['tasks'] if entry['symbol']==fact['symbol']]
    record, = [entry for entry in report['results'] if entry['symbol']==fact['symbol']]
    if (plan.get('after_close_day')!=day or task['end']!=day
            or report['protocol_sha256']!=inputs[protocol]
            or report['maximum_requests']!=plan['maximum_requests'] or len(report['results'])!=len(plan['tasks'])
            or not record['ok'] or record['http_status']!=200 or record['url']!=URL
            or record['params']!=parameters(task)):
        raise ValueError('Missing exact completed-session SSE request')
    start = primary.after_close(record['started_at'],day)
    finish = primary.after_close(record['finished_at'],day)
    collected = primary.after_close(report['observed_at'],day)
    reviewed, cutoff = primary.stamp(review['reviewed_at']), primary.stamp(spec['registered_at'])
    wire_time = parsedate_to_datetime(record['server_date'])
    if not (primary.stamp(plan['registered_at'])<=start<=finish<=collected<=reviewed<=cutoff
            and (cutoff-finish).total_seconds()<=600
            and (start-wire_time).total_seconds()<=5
            and (wire_time-finish).total_seconds()<=5):
        raise ValueError('Stale or out-of-order SSE response clock')
    path = record['source_file']
    if inputs.get(path)!=record['source_sha256']:
        raise ValueError('Unbound SSE original bytes')
    sealed = primary.checked(path,inputs[path])
    rows = rows_from_response(sealed.read_bytes(),task)
    if rows!=record['rows']:
        raise ValueError('Recorded SSE rows differ from the original')
    trade, = [row for row in rows if row['controlType']=='TR']
    first = fact['first_suspended_session']
    if (fact['symbol'][:2]!='sh' or not task['start']<=first<day
            or fact['through_session']!=day or trade['type']!='LXTP' or trade['endStopDate']
            or trade['startStopDate']!=first.replace('-','') or not trade['stopReason']):
        raise ValueError('No matching active SSE continuous-suspension record')
    year, month, date = map(int,first.split('-'))
    pattern = rf'{year}年0?{month}月0?{date}日.{{0,24}}?停牌'
    if not any(re.search(pattern,''.join(ref['quote'].split())) for ref in fact['primary_refs']):
        raise ValueError('Issuer original does not identify the SSE start date')
    return trade


def required_sessions(manifest_path, spec, symbols, sessions):
    review = primary.read(manifest_path)
    if not any(fact['basis']==BASIS for fact in review['records']):
        return legacy.required_sessions(manifest_path,spec,symbols,sessions)
    if review['input_sha256'].get(REGISTRY)!=checked_registry():
        raise ValueError('Missing registration for the SSE suspension evidence')
    with patch.object(primary,'BASES',primary.BASES | {BASIS,legacy.BASIS}):
        required = primary.required_sessions(manifest_path,spec,symbols,sessions)
    for fact in review['records']:
        if fact['basis']==BASIS:
            verify_exchange(fact,review,spec)
        elif fact['basis']==legacy.BASIS:
            legacy.closed_interval(fact,review,spec)
    return required
