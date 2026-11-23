"""Current-context auditor with a verified Eastmoney-to-Sina benchmark fallback."""
import argparse
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from io import BytesIO
import json
import math
from pathlib import Path
import re
from urllib.parse import urlparse

import numpy as np
import pandas as pd

import asr_current_context_v80 as collector
import asr_signal_audit_v87 as evidence
from asr_forward_v53 import current_session, main_board
from asr_quote_eval_v81 import stamp

ROOT = evidence.ROOT
REGISTRY = 'research/asr_v88_current_context.json'


def reason(name):
    value = re.sub(r'\s+', '', str(name)).upper()
    evidence.require(bool(value) and value not in {'NONE','NAN'}, 'Unknown roster name')
    if 'ST' in value or '退' in value: return 'RISK_OR_EXIT_NAME'
    if value.startswith(('N','C')): return 'NEW_LISTING_NAME'
    return None


def benchmark_frame(frame, day):
    frame = frame.copy()
    frame['date'] = pd.to_datetime(frame.date, errors='raise').dt.strftime('%Y-%m-%d')
    frame = frame[frame.date.between('2025-01-01', day)].reset_index(drop=True)
    evidence.require(not frame.empty and not frame.date.duplicated().any() and frame.date.is_monotonic_increasing
        and frame.date.iloc[-1] == day and pd.to_datetime(frame.date).dt.dayofweek.lt(5).all(), 'Stale/invalid benchmark calendar')
    for col in frame.columns[1:]: frame[col] = pd.to_numeric(frame[col], errors='raise')
    prices = frame[['open','close','high','low']]
    evidence.require(np.isfinite(prices.to_numpy()).all() and prices.gt(0).all().all(), 'Invalid benchmark OHLC')
    evidence.require(frame.high.ge(frame[['open','close','low']].max(axis=1)-.011).all()
        and frame.low.le(frame[['open','close']].min(axis=1)+.011).all(), 'Invalid benchmark bounds')
    for col in ('volume','amount'):
        if col in frame:
            evidence.require(np.isfinite(frame[col]).all() and frame[col].ge(0).all(), 'Invalid benchmark units')
    return frame


def benchmark_from_bytes(request, body, job, day):
    if job == 'benchmark_eastmoney':
        params = request['params']; data = json.loads(body)
        evidence.require(request['url'] == 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
            and params['secid'] == '1.000300' and params['fqt'] == '0' and params['klt'] == '101'
            and params['beg'] == '20250101' and params['end'] == day.replace('-','')
            and data['rc'] == 0 and data['data']['code'] == '000300' and data['data']['market'] == 1,
            'Wrong primary benchmark identity/window')
        cells = [row.split(',')[:7] for row in data['data']['klines']]
        return benchmark_frame(pd.DataFrame(cells, columns=['date','open','close','high','low','volume','amount']), day)
    evidence.require(job == 'benchmark_sina' and request['url'] ==
        'https://finance.sina.com.cn/realstock/company/sh000300/hisdata/klc_kl.js'
        and request['params'] == {'d':'2020_2_4'}, 'Wrong backup benchmark endpoint')
    text = body.decode('utf-8')
    match = re.match(r'\s*var\s+KLC_KL_sh000300\s*=\s*', text)
    evidence.require(match is not None, 'Wrong encoded benchmark identity')
    value, finish = json.JSONDecoder().raw_decode(text, match.end())
    evidence.require(isinstance(value, str) and bool(value) and
        re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*', text[finish:]) is not None, 'Executable/invalid benchmark trailer')
    from akshare.stock.cons import hk_js_decode
    import py_mini_racer
    js = py_mini_racer.MiniRacer()
    try:
        js.eval(hk_js_decode); decoded = pd.DataFrame(js.call('d', value))
    finally:
        js.close()
    evidence.require(list(decoded.columns) == ['date','open','high','low','close','volume'], 'Unknown decoded index schema')
    return benchmark_frame(decoded, day)


def roster_from_bytes(request, body, market, day):
    output = []
    if market == 'sse':
        evidence.require(request['url'] == 'https://query.sse.com.cn/sseQuery/commonQuery.do'
            and request['params']['STOCK_TYPE'] == '1', 'Wrong SSE roster endpoint')
        data = json.loads(body)
        evidence.require(int(data['pageHelp']['total']) == len(data['result']) > 0, 'Incomplete SSE pagination')
        for row in data['result']:
            output.append(dict(symbol='sh'+row['A_STOCK_CODE'], name=row['SEC_NAME_CN'], exchange=market,
                board='主板', listing_date=str(pd.Timestamp(row['LIST_DATE']).date()), reason=reason(row['SEC_NAME_CN'])))
    else:
        evidence.require(market == 'szse' and request['url'] == 'https://www.szse.cn/api/report/ShowReport'
            and request['params']['SHOWTYPE'] == 'xlsx' and request['params']['TABKEY'] == 'tab1', 'Wrong SZSE roster endpoint')
        frame = pd.read_excel(BytesIO(body), dtype={'A股代码':str})
        evidence.require(not frame.empty and frame[['A股代码','A股简称','A股上市日期','板块']].notna().all().all()
            and frame['板块'].isin(['主板','创业板']).all(), 'Unknown SZSE roster fields/board')
        for row in frame.to_dict('records'):
            output.append(dict(symbol='sz'+row['A股代码'], name=row['A股简称'], exchange=market, board=row['板块'],
                listing_date=str(pd.Timestamp(row['A股上市日期']).date()),
                reason=reason(row['A股简称']) if row['板块'] == '主板' else 'EXCLUDED_BOARD'))
    evidence.require(bool(output) and len({r['symbol'] for r in output}) == len(output), 'Missing/duplicate exchange identities')
    for row in output:
        reason(row['name'])
        evidence.require(re.fullmatch(r'(sh|sz)\d{6}', row['symbol']) is not None
            and (row['board'] == '主板') == main_board(row['symbol']) and row['listing_date'] <= day, 'Invalid board/code/listing date')
    return output


def risk_from_bytes(rows):
    output, total = [], None
    for page, row in enumerate(rows, 1):
        request, data = row['request'], json.loads(row['body'])
        evidence.require(request['url'] == 'https://40.push2.eastmoney.com/api/qt/clist/get'
            and request['params']['fs'] == 'm:0 f:4,m:1 f:4' and request['params']['pn'] == str(page)
            and request['params']['pz'] == '100' and data['rc'] == 0, 'Wrong risk request/page')
        payload = data['data']
        if total is None: total = payload['total']
        evidence.require(type(total) is int and 0 < total <= 500 and payload['total'] == total, 'Changed/unbounded risk total')
        cells = payload['diff']; cells = list(cells.values()) if isinstance(cells, dict) else cells
        evidence.require(len(cells) == min(100, max(0,total-(page-1)*100)), 'Incomplete risk page')
        for cell in cells:
            evidence.require(cell['f13'] in (0,1) and re.fullmatch(r'\d{6}', cell['f12']) is not None
                and reason(cell['f14']) == 'RISK_OR_EXIT_NAME', 'Invalid risk identity/name')
            output.append(dict(symbol=('sh' if cell['f13'] == 1 else 'sz') + cell['f12'], name=cell['f14']))
    evidence.require(total is not None and len(rows) == math.ceil(total/100)
        and len(output) == len({r['symbol'] for r in output}) == total, 'Risk pagination incomplete/duplicated')
    return output


def selected_benchmark(results):
    expected = ['sse','szse','risk','benchmark_eastmoney']
    jobs = {r['job']:r for r in results}
    evidence.require(len(jobs) == len(results) and all(jobs.get(n,{}).get('ok') for n in ('sse','szse','risk','clocks')),
                     'Required context sources unavailable')
    primary = jobs.get('benchmark_eastmoney')
    evidence.require(primary is not None, 'Primary benchmark attempt missing')
    if primary['ok']:
        selected = 'benchmark_eastmoney'
    else:
        expected.append('benchmark_sina'); selected = 'benchmark_sina'
        evidence.require(jobs.get(selected,{}).get('ok'), 'No valid benchmark source')
    expected.append('clocks')
    evidence.require([r['job'] for r in results] == expected, 'Unregistered job order or unnecessary backup call')
    return selected


def inspect_job(directory, result, day, registered, finished):
    job = result['job']; worker = directory / job
    request = evidence.read(worker / 'request.json')
    evidence.require(request == dict(job=job, day=day, directory=str(worker.resolve())), 'Wrong context worker request')
    deadline = result.get('error_type') == 'HARD_DEADLINE'
    if deadline:
        evidence.require(result == evidence.read(worker / 'deadline.json') and result['child_reaped'], 'Missing reaped deadline receipt')
    elif (worker / 'result.json').exists():
        evidence.require(result == evidence.read(worker / 'result.json'), 'Context result changed')
    else:
        evidence.require(result.get('error_type') == 'WORKER_EXIT' and not result['ok'], 'Context result missing')
    start = evidence.clock(result['started_at'],day,registered,finished) if 'started_at' in result else registered
    end = evidence.clock(result['finished_at'],day,start,finished) if 'finished_at' in result else finished
    files = sorted(worker.glob('http/*/request.json'))
    host, cap, _ = collector.JOBS[job]
    evidence.require(len(files) <= cap and [p.parent.name for p in files] == ['%02d' % (i+1) for i in range(len(files))], 'Context request cap/sequence changed')
    rows = []
    for file in files:
        request = evidence.read(file); parsed = urlparse(request['url'])
        evidence.require(request['method'].lower() == 'get' and parsed.scheme == 'https' and parsed.hostname == host
            and request['retries'] == request['redirects_followed'] == 0, 'Unregistered context request')
        started = evidence.clock(request['started_at'],day,start,end)
        if not file.with_name('receipt.json').exists():
            evidence.require(not result['ok'] and deadline, 'Selected response missing receipt')
            continue
        receipt = evidence.read(file.with_name('receipt.json'))
        evidence.require(all(receipt.get(k) == v for k,v in request.items()), 'Context HTTP receipt changed')
        evidence.clock(receipt['finished_at'],day,started,end)
        response = file.with_name('response.bin')
        if response.exists(): evidence.require(evidence.sha(response) == receipt['response_sha256'], 'Changed context response bytes')
        if result['ok']:
            evidence.require(receipt['ok'] and receipt['http_status'] == 200 and response.exists(), 'Selected source HTTP failed')
        rows.append(dict(request=request, body=response.read_bytes() if response.exists() else None,
                         receipt=receipt))
    if result['ok']:
        evidence.require(bool(rows) and result['http_requests'] == len(files), 'Successful context request count changed')
    return rows, len(files)


def reconstruct(protocol):
    spec = evidence.read(protocol)
    directory, public = evidence.path(spec['data_directory']), evidence.path(spec['report_directory'])
    summary = evidence.read(public / 'summary.json')
    evidence.require(summary['spec_sha256'] == evidence.sha(protocol) and summary['day'] == spec['day'], 'Context protocol binding changed')
    evidence.committed(protocol, summary['registration_commit'])
    for file, digest in spec['frozen_sha256'].items(): evidence.require(evidence.sha(file) == digest, 'Changed context implementation: ' + file)
    files = {str(p.relative_to(directory)):evidence.sha(p) for p in directory.rglob('*') if p.is_file()}
    evidence.require(files == summary['source_files_sha256'], 'Incomplete/changed context evidence inventory')
    evidence.require(spec['maximum_http_requests'] == 10, 'Unregistered context budget')
    registered = evidence.clock(spec['registered_at'],spec['day'])
    finished = evidence.clock(summary['finished_at'],spec['day'],registered,datetime.now(timezone.utc))
    selected = selected_benchmark(summary['results'])
    jobs = {r['job']:r for r in summary['results']}; collected, calls = {}, 0
    for result in summary['results']:
        rows, count = inspect_job(directory, result, spec['day'], registered, finished)
        collected[result['job']] = rows; calls += count
    evidence.require(calls == summary['actual_http_requests'] <= spec['maximum_http_requests'], 'Context request accounting mismatch')
    listings = []
    for market in ('sse','szse'):
        evidence.require(len(collected[market]) == 1, 'Official roster request count changed')
        row = collected[market][0]
        reconstructed = roster_from_bytes(row['request'],row['body'],market,spec['day'])
        saved = jobs[market]
        evidence.require(evidence.sha(saved['roster']) == saved['roster_sha256'] and reconstructed == evidence.read(saved['roster'])
            and len(reconstructed) == saved['rows'], 'Official roster reconstruction mismatch')
        listings.extend(reconstructed)
    evidence.require(len({r['symbol'] for r in listings}) == len(listings), 'Cross-exchange duplicate identities')
    risk = risk_from_bytes(collected['risk']); saved = jobs['risk']
    evidence.require(risk == evidence.read(saved['risk']) and evidence.sha(saved['risk']) == saved['risk_sha256']
        and len(risk) == saved['rows'], 'Risk list reconstruction mismatch')
    risk_ids = {r['symbol'] for r in risk}; universe, disagreements = [], []
    for row in sorted(listings,key=lambda r:r['symbol']):
        one = dict(row, provider_risk_member=row['symbol'] in risk_ids)
        if row['board'] == '主板' and (row['reason'] == 'RISK_OR_EXIT_NAME') != one['provider_risk_member']:
            disagreements.append(row['symbol'])
        if one['reason'] is None and one['provider_risk_member']: one['reason'] = 'PROVIDER_RISK_BOARD'
        universe.append(one)
    evidence.require(not disagreements, 'Official name and provider risk status disagree')
    row = collected[selected][0]
    benchmark = benchmark_from_bytes(row['request'],row['body'],selected,spec['day'])
    saved = jobs[selected]
    evidence.require(evidence.sha(saved['benchmark']) == saved['benchmark_sha256'] and len(benchmark) == saved['rows']
        and benchmark.date.iloc[0] == saved['first'] and benchmark.date.iloc[-1] == saved['last'], 'Benchmark metadata changed')
    pd.testing.assert_frame_equal(pd.read_parquet(evidence.path(saved['benchmark'])),benchmark,check_exact=True)
    evidence.require(len(collected['clocks']) == 1 and collected['clocks'][0]['request']['url'] ==
                     'https://hq.sinajs.cn/list=sh000300,sz399001', 'Wrong clock endpoint')
    row = collected['clocks'][0]; observed = stamp(row['receipt']['finished_at'])
    parsed = re.findall(r'var\s+hq_str_(sh000300|sz399001)="([^"\r\n]*)";',row['body'].decode('gb18030'))
    evidence.require(len(parsed) == 2 and {r[0] for r in parsed} == {'sh000300','sz399001'}, 'Missing/duplicate index clocks')
    clocks = {}
    for symbol, body in parsed:
        cells = body.split(',')
        evidence.require(len(cells) >= 32, 'Unknown index clock schema')
        value = datetime.fromisoformat(cells[30]+'T'+cells[31]).replace(tzinfo=collector.LOCAL)
        evidence.require(value.date().isoformat() == spec['day'] and value.time() >= time(15)
            and value <= observed + timedelta(seconds=5), 'Stale/intraday/future provider clock')
        clocks[symbol] = value.isoformat()
    evidence.require(clocks == jobs['clocks']['clocks'], 'Provider clocks changed')
    evidence.require(summary['new_training_runs'] == summary['new_account_replays'] == summary['new_full_pool_signal_days'] == 0
        and summary['qualified_win_rate'] is None, 'Context acquisition scope changed')
    return spec, summary, universe, benchmark, clocks, selected, calls


def paths(day):
    evidence.require(datetime.fromisoformat(day).date().isoformat() == day, 'Invalid context date')
    return (ROOT / 'data_research/asr_v88/current_context' / day,
            ROOT / 'reports_v3/asr_v88/current_context' / day,
            ROOT / 'research/asr_daily_contracts' / day / 'current_context_v88.json')


def registry():
    evidence.committed(REGISTRY); spec = evidence.read(REGISTRY)
    for file, digest in spec['frozen_sha256'].items(): evidence.require(evidence.sha(file) == digest, 'Changed context audit registry input: ' + file)
    return spec


def prepare(day):
    now = datetime.now(timezone.utc); current_session(day,now)
    rules = registry()
    evidence.require(day >= rules['earliest_context_date'] and stamp(rules['registered_at']) <= now, 'Earlier context date/registry')
    directory, public, protocol = paths(day)
    evidence.require(not directory.exists() and not public.exists() and not protocol.exists(), 'Context date already reserved')
    spec = dict(phase='v88-dated-dual-benchmark-current-context',day=day,registered_at=now.isoformat(),
        data_directory=str(directory.relative_to(ROOT)),report_directory=str(public.relative_to(ROOT)),
        maximum_runs=1,maximum_http_requests=10,registry=REGISTRY,registry_sha256=evidence.sha(REGISTRY),
        frozen_sha256=dict(rules['frozen_sha256'],**{REGISTRY:evidence.sha(REGISTRY)}))
    protocol.parent.mkdir(parents=True,exist_ok=True); collector.write_json(protocol,spec)
    return protocol


def load(protocol):
    rules = registry(); spec = evidence.read(protocol); evidence.committed(protocol)
    directory, public, canonical = paths(spec['day'])
    evidence.require(evidence.path(protocol) == canonical and spec['phase'] == 'v88-dated-dual-benchmark-current-context'
        and spec['day'] >= rules['earliest_context_date'] and spec['registry'] == REGISTRY
        and spec['registry_sha256'] == evidence.sha(REGISTRY) and ROOT / spec['data_directory'] == directory
        and ROOT / spec['report_directory'] == public
        and spec['maximum_runs'] == 1 and spec['maximum_http_requests'] == 10
        and spec['frozen_sha256'] == dict(rules['frozen_sha256'],**{REGISTRY:evidence.sha(REGISTRY)}), 'Changed dated context contract')
    evidence.clock(spec['registered_at'],spec['day'],stamp(rules['registered_at']),datetime.now(timezone.utc))
    return spec


def collect(protocol):
    load(protocol)
    collector.run(protocol)


def verify(protocol):
    load(protocol)
    spec, summary, universe, benchmark, clocks, selected, calls = reconstruct(protocol)
    public = evidence.path(spec['report_directory'])
    evidence.require(not (public / 'context_audit.json').exists() and not (public / 'current_universe.json').exists(), 'Audit outputs already reserved')
    main = [r for r in universe if r['board'] == '主板']; eligible = [r for r in universe if r['reason'] is None]
    collector.write_json(public / 'current_universe.json',universe)
    output = dict(status='PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING',phase='v88-independent-dual-benchmark-context-audit',
        verifier_sha256=evidence.sha(Path(__file__)),registry_sha256=evidence.sha(REGISTRY),
        summary_sha256=evidence.sha(public / 'summary.json'),day=spec['day'],http_requests=calls,
        exchange_rows=len(universe),main_board_rows=len(main),main_name_exclusions=dict(Counter(r['reason'] for r in main if r['reason'])),
        provider_risk_rows=next(r['rows'] for r in summary['results'] if r['job'] == 'risk'),
        provider_risk_in_main=sum(r['provider_risk_member'] for r in main),risk_disagreements=[],eligible_symbols=len(eligible),
        current_universe=str((public / 'current_universe.json').relative_to(ROOT)),current_universe_sha256=evidence.sha(public / 'current_universe.json'),
        benchmark_sessions=len(benchmark),benchmark_provider=selected,benchmark_fallback_used=selected == 'benchmark_sina',
        clocks=clocks,current_snapshot_crosschecked=True,szse_file_completeness_independently_certified=False,
        historical_st_complete=False,historical_pit_complete=False,new_full_pool_signal_days=0,qualified_win_rate=None)
    collector.write_json(public / 'context_audit.json',output)
    return public / 'context_audit.json'


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__); commands=parser.add_subparsers(dest='action',required=True)
    commands.add_parser('prepare').add_argument('--day',required=True)
    for command in ('collect','verify'): commands.add_parser(command).add_argument('protocol')
    args=parser.parse_args(); result=prepare(args.day) if args.action == 'prepare' else globals()[args.action](args.protocol)
    if result is not None: print(result.relative_to(ROOT))
