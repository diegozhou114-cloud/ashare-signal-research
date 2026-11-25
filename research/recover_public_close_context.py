"""Recover a closing capture with verified Tencent index and Sina risk names."""
from contextlib import contextmanager
import json
from datetime import datetime, timezone
from pathlib import Path
import re
from unittest.mock import patch
import sys

import pandas as pd
import requests

import asr_four_model_forward_v86 as forward
from asr_context_audit_v88 import benchmark_frame, inspect_job, reason, roster_from_bytes
from asr_current_context_v80 import ContextHTTP, run_job
from asr_eastmoney_pairs_v78 import utcnow, write_json
from asr_market_data_v145 import URL, tencent_params
from asr_signal_audit_v87 import clock, committed, path, read, require, sha, stamp
from calendar_v3 import previous_session
from research import capture_completed_session_batch as capture
from research import run_public_close_session as close
from research.collect_public_market_snapshot import collect as collect_market
from research.evaluate_public_opening_snapshot import openings
from research.sealed_audit_inputs import check_sealed_inputs

SINA_NAME_URL = 'https://hq.sinajs.cn/list='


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


def missing_risk_names(directory, symbols, day, *, fetch=False):
    names = {}
    for offset in range(0, len(symbols), 50):
        batch = symbols[offset:offset+50]
        group = path(directory)/str(offset)
        url = SINA_NAME_URL + ','.join(batch)
        if fetch:
            with ContextHTTP(group, 'hq.sinajs.cn', 1):
                requests.get(url, headers={'Referer':'https://finance.sina.com.cn/'})
        receipt = read(group/'01/receipt.json')
        raw = group/'01/response.bin'
        require(receipt['ok'] and receipt['url'] == url and receipt['http_status'] == 200
                and sha(raw) == receipt['response_sha256'], 'Invalid Sina risk supplement receipt')
        clock(receipt['finished_at'], day)
        rows = {}
        for line in raw.read_bytes().decode('gb18030').splitlines():
            if not line.strip():
                continue
            item = re.fullmatch(r'var hq_str_((?:sh|sz)\d{6})="([^"]*)";', line.strip())
            require(item is not None and item[1] in batch and item[1] not in rows,
                    'Unexpected Sina risk supplement identity')
            fields = item[2].split(',')
            require(len(fields) >= 32 and fields[30] == day and fields[31] >= '15:00:00',
                    'Stale Sina risk supplement')
            rows[item[1]] = fields[0]
        require(set(rows) == set(batch), 'Incomplete Sina risk supplement')
        names.update(rows)
    return names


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
    missing = sorted(row['symbol'] for row in roster if row['board'] == '主板' and row['symbol'] not in names)
    if missing and 'sina_risk_supplement' in spec:
        names.update(missing_risk_names(spec['sina_risk_supplement'], missing, day))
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
        sina_risk_names_supplemented=len(missing),
        eligible_symbols=sum(r['reason'] is None for r in roster),checked_at=utcnow()))
    return output


@contextmanager
def use_recovered_context(protocol):
    committed(protocol)
    spec = read(protocol)
    directory = path(spec['report_directory'])
    audited = directory/'context_audit.json'

    def current_context(request):
        require(request['day'] == spec['day'] and request['context_protocol'] == protocol,
                'Recovery cannot supply another context')
        check_sealed_inputs(audited, spec['frozen_sha256'])
        audit = read(audited)
        require(audit['summary_sha256'] == sha(directory/'summary.json'), 'Changed context summary')
        summary = read(directory/'summary.json')
        require(summary['spec_sha256'] == sha(protocol), 'Changed recovery contract')
        require(sha(audit['current_universe']) == audit['current_universe_sha256'], 'Changed roster')
        require(sha(summary['benchmark']) == summary['benchmark_sha256'], 'Changed benchmark')
        universe = read(audit['current_universe'])
        eligible = [r for r in universe if r['reason'] is None]
        return eligible, pd.read_parquet(path(summary['benchmark'])), audit

    with (patch.object(forward,'current_context',current_context),
          patch.object(capture,'current_context',current_context)):
        yield


def recover_from_failed_context(protocol):
    initial = read(protocol)
    day = initial['day']
    receipt = str((path(initial['report_directory'])/'summary.json').relative_to(close.ROOT))
    results = {row['job']:row for row in read(receipt)['results']}
    prior_day = previous_session(day).date().isoformat()
    previous = f'reports_v3/asr_batch_current/{prior_day}/audit/verification.json'
    committed(previous)
    old = read(previous)
    require(old['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and old['benchmark_sessions'][-1] == prior_day,
            'The preceding benchmark archive is unavailable')

    probe = path(initial['data_directory'])
    if not all(results[job]['ok'] for job in ('sse','szse','clocks')):
        probe = probe.with_name(probe.name+'_recovery_probe')
        for job in ('sse','szse','clocks'):
            require(run_job(probe/job, job, day)['ok'], f'{job} unavailable for context recovery')

    market = probe.with_name(probe.name+'_sina_market')
    collect_market(market, ('sina',))
    sina = market/'sina'
    require((sina/'result.json').is_file(), 'Sina market snapshot unavailable for context recovery')
    names = set(pd.read_parquet(sina/'quotes.parquet', columns=['代码'])['代码'])
    missing = sorted(row['symbol'] for exchange in ('sse','szse') for row in read(probe/exchange/'roster.json')
                     if row['board'] == '主板' and row['symbol'] not in names)
    supplement = market/'sina_risk_supplement'
    if missing:
        missing_risk_names(supplement, missing, day, fetch=True)
    closing_quote = probe/'clocks/http/01/response.bin'
    root = path(protocol).with_name('current_context_recovered.json')
    assets = [protocol,receipt,previous,__file__,
              *[file for job in ('sse','szse','clocks') for file in sorted((probe/job).rglob('*')) if file.is_file()],
              *[file for file in sorted(sina.glob('*')) if file.is_file()],
              *[file for file in sorted(supplement.rglob('*')) if file.is_file()]]
    recovery = dict(
        day=day,registered_at=utcnow(),failed_registration=initial['registered_at'],
        failed_context_summary=receipt,exchange_roster_probe=str(probe),previous_closing_audit=previous,
        sina_snapshot=str(sina),sina_closing_quote=str(closing_quote),
        sina_risk_supplement=str(supplement),
        data_directory=initial['data_directory']+'_recovered',
        report_directory=initial['report_directory']+'_recovered',
        frozen_sha256={str(path(file).relative_to(close.ROOT)):sha(file) for file in assets},
    )
    write_json(root,recovery)
    close.commit([root,path(receipt)], f'Register {day} verified closing context recovery')
    relative = str(root.relative_to(close.ROOT))
    collect(relative)
    return relative, validate(relative)


def run(protocol, issuer_halt):
    spec = recovery_inputs(protocol)
    with (patch.object(close,'prepare_context',return_value=Path(protocol).resolve()),
          patch.object(close,'commit',side_effect=close.commit) as commit,
          patch.object(close,'collect_context',collect),
          patch.object(close,'verify_context',validate),
          use_recovered_context(protocol)):
        original_commit = commit.side_effect

        def commit_new(files, message):
            if files != [Path(protocol).resolve()]:
                original_commit(files,message)

        commit.side_effect = commit_new
        close.run(spec['day'],issuer_halt=issuer_halt)


if __name__ == '__main__':
    run(*sys.argv[1:])
