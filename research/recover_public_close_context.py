"""Recover a closing capture with verified Tencent index and Sina risk names."""
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import sys

import pandas as pd
import requests

import asr_four_model_forward_v86 as forward
from asr_context_audit_v88 import benchmark_frame, inspect_job, reason, roster_from_bytes
from asr_current_context_v80 import ContextHTTP
from asr_eastmoney_pairs_v78 import utcnow, write_json
from asr_market_data_v145 import URL, tencent_params
from asr_signal_audit_v87 import clock, committed, path, read, require, sha, stamp
from research import capture_completed_session_batch as capture
from research import run_public_close_session as close
from research.evaluate_public_opening_snapshot import openings


def recovery_inputs(protocol):
    committed(protocol)
    spec = read(protocol)
    for filename, digest in spec['frozen_sha256'].items():
        require(sha(filename) == digest, 'Changed recovery receipt: '+filename)
    return spec


def collect(protocol):
    spec = recovery_inputs(protocol)
    day = spec['day']
    root = path(spec['data_directory'])
    root.mkdir(parents=True)
    params = tencent_params('sh000300', '2025-01-01', day)
    with ContextHTTP(root/'benchmark_tencent', 'proxy.finance.qq.com', 1):
        response = requests.get(URL, params=params)
    require(response.status_code == 200, 'Tencent benchmark unavailable')


def validate(protocol):
    spec = recovery_inputs(protocol)
    day = spec['day']
    roster = []
    readiness = path(spec['exchange_roster_probe'])
    previous = read(spec['previous_closing_audit'])
    registered = stamp(spec['registered_at'])
    now = datetime.now(timezone.utc)
    for exchange in ('sse','szse'):
        job = read(readiness/exchange/'result.json')
        require(job['ok'], 'Official exchange roster unavailable')
        entries, count = inspect_job(readiness, job, day, stamp(spec['failed_registration']), now)
        require(count == 1, 'Unexpected exchange roster request count')
        row, = entries
        roster += roster_from_bytes(row['request'], row['body'], exchange, day)
    require(len({r['symbol'] for r in roster}) == len(roster), 'Duplicate exchange identities')

    _, sina_receipt = openings('sina', spec['sina_snapshot'], day)
    table = pd.read_parquet(path(spec['sina_snapshot'])/'quotes.parquet')
    names = dict(zip(table['代码'],table['名称'],strict=True))
    risk_count = 0
    for row in roster:
        if row['board'] != '主板':
            row['provider_risk_member'] = False
            continue
        symbol = row['symbol']
        require(symbol in names and reason(names[symbol]) == row['reason'],
                'Primary roster and Sina risk screen disagree: '+symbol)
        row['provider_risk_member'] = reason(names[symbol]) == 'RISK_OR_EXIT_NAME'
        risk_count += row['provider_risk_member']

    response = path(spec['data_directory'])/'benchmark_tencent/01'
    receipt = read(response/'receipt.json')
    params = tencent_params('sh000300', '2025-01-01', day)
    body = response/'response.bin'
    require(receipt['ok'] and receipt['http_status'] == 200 and receipt['url'] == URL
            and receipt['params'] == params and sha(body) == receipt['response_sha256'],
            'Wrong Tencent benchmark response')
    clock(receipt['finished_at'], day, registered, now)
    text = body.read_text().strip()
    prefix = params['_var']+'='
    require(text.startswith(prefix), 'Unexpected Tencent benchmark envelope')
    payload = json.loads(text[len(prefix):].removesuffix(';'))
    require(payload['code'] == 0 and set(payload['data']) == {'sh000300'}, 'Wrong index identity')
    fields = ['date','open','close','high','low','volume']
    frame = benchmark_frame(pd.DataFrame([r[:6] for r in payload['data']['sh000300']['day']],columns=fields),day)
    require(frame.date.tolist() == previous['benchmark_sessions']+[day], 'Changed official benchmark session prefix')
    quote = path(spec['sina_closing_quote'])
    original = quote.read_bytes().decode('gb18030').splitlines()[0]
    require(original.startswith('var hq_str_sh000300="'), 'Wrong closing cross-check index')
    cells = original.split('"')[1].split(',')
    require(cells[30] == day and cells[31] >= '15:00:00', 'Stale independent index quote')
    last = frame.iloc[-1]
    require(all(abs(last[key]-float(cells[pos])) <= .0051
                for key,pos in zip(('open','close','high','low'),(1,3,4,5),strict=True)),
            'Tencent OHLC disagrees with the same-day Sina closing quote')

    root = path(spec['report_directory'])
    root.mkdir(parents=True)
    universe = root/'current_universe.json'
    benchmark = path(spec['data_directory'])/'benchmark.parquet'
    frame.to_parquet(benchmark,index=False)
    write_json(universe, sorted(roster,key=lambda r:r['symbol']))
    summary = root/'summary.json'
    write_json(summary,dict(day=day,spec_sha256=sha(protocol),benchmark_provider='tencent_index',
                            benchmark=str(benchmark),benchmark_sha256=sha(benchmark),
                            risk_provider='sina_same_session_market_snapshot',sina_receipt=sina_receipt,
                            failed_context_sha256=spec['frozen_sha256'][spec['failed_context_summary']]))
    output = root/'context_audit.json'
    write_json(output,dict(status='PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING', day=day,
        current_universe=str(universe),current_universe_sha256=sha(universe),summary_sha256=sha(summary),
        risk_disagreements=[],benchmark_provider='tencent_index',provider_risk_in_main=risk_count,
        eligible_symbols=sum(r['reason'] is None for r in roster),checked_at=utcnow()))
    return output


def run(protocol, issuer_halt):
    spec = recovery_inputs(protocol)

    def current_context(request):
        require(request['day'] == spec['day'] and request['context_protocol'] == protocol,
                'Recovery cannot supply another context')
        directory = path(spec['report_directory'])
        audit = read(directory/'context_audit.json')
        committed(directory/'context_audit.json')
        require(audit['summary_sha256'] == sha(directory/'summary.json'), 'Changed context summary')
        summary = read(directory/'summary.json')
        require(summary['spec_sha256'] == sha(protocol), 'Changed recovery contract')
        require(sha(audit['current_universe']) == audit['current_universe_sha256'], 'Changed roster')
        require(sha(summary['benchmark']) == summary['benchmark_sha256'], 'Changed benchmark')
        universe = read(audit['current_universe'])
        eligible = [r for r in universe if r['reason'] is None]
        return eligible, pd.read_parquet(path(summary['benchmark'])), audit

    with (patch.object(close,'prepare_context',return_value=Path(protocol).resolve()),
          patch.object(close,'commit',side_effect=close.commit) as commit,
          patch.object(close,'collect_context',collect),
          patch.object(close,'verify_context',validate),
          patch.object(forward,'current_context',current_context),
          patch.object(capture,'current_context',current_context)):
        original_commit = commit.side_effect

        def commit_new(files, message):
            if files != [Path(protocol).resolve()]:
                original_commit(files,message)

        commit.side_effect = commit_new
        close.run(spec['day'],issuer_halt=issuer_halt)


if __name__ == '__main__':
    run(*sys.argv[1:])
