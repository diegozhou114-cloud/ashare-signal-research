"""Rebuild current listings, risk membership and clocks from retained bytes."""
from collections import Counter
from datetime import datetime, time, timedelta
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json

LOCAL = ZoneInfo('Asia/Shanghai')


def read(path):
    return json.loads((ROOT / path).read_text())


def reason(name):
    value = re.sub(r'\s+', '', str(name)).upper()
    assert value and value not in {'NONE', 'NAN'}
    if 'ST' in value or '退' in value:
        return 'RISK_OR_EXIT_NAME'
    if value.startswith(('N', 'C')):
        return 'NEW_LISTING_NAME'
    return None


def verify(protocol):
    spec = read(protocol)
    public, directory = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    summary = read(public / 'summary.json')
    assert summary['spec_sha256'] == sha(ROOT / protocol)
    assert subprocess.check_output(['git', 'show', summary['registration_commit']+':'+protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / path) == digest, path
    for path, digest in summary['source_files_sha256'].items():
        assert sha(directory / path) == digest, path
    jobs = {r['job']:r for r in summary['results']}
    assert set(jobs) == {'sse', 'szse', 'risk', 'benchmark_eastmoney', 'clocks'}
    assert all(r['ok'] for r in jobs.values())
    http = []
    for path in directory.glob('*/http/*/request.json'):
        request, receipt = read(path), read(path.with_name('receipt.json'))
        assert request['url'] == receipt['url'] and request.get('params') == receipt.get('params')
        assert receipt['ok'] and receipt['http_status'] == 200
        assert receipt['retries'] == receipt['redirects_followed'] == 0
        assert sha(path.with_name('response.bin')) == receipt['response_sha256']
        for key in ['started_at', 'finished_at']:
            stamp = datetime.fromisoformat(receipt[key])
            assert stamp.astimezone(LOCAL).date().isoformat() == spec['day']
            assert stamp.astimezone(LOCAL).time() >= time(15,10)
        assert datetime.fromisoformat(spec['registered_at']) <= datetime.fromisoformat(receipt['started_at']) <= datetime.fromisoformat(receipt['finished_at'])
        http.append(path)
    assert len(http) == summary['actual_http_requests'] == 8
    listings = []
    for market in ['sse', 'szse']:
        first = directory / market / 'http/01'
        request = read(first / 'request.json')
        if market == 'sse':
            assert request['url'] == 'https://query.sse.com.cn/sseQuery/commonQuery.do'
            assert request['params']['STOCK_TYPE'] == '1'
            payload = read(first / 'response.bin')
            raw_rows = payload['result']
            assert int(payload['pageHelp']['total']) == len(raw_rows)
            reconstructed = [dict(symbol='sh'+r['A_STOCK_CODE'], name=r['SEC_NAME_CN'], exchange=market,
                                  board='主板', listing_date=str(pd.Timestamp(r['LIST_DATE']).date()),
                                  reason=reason(r['SEC_NAME_CN'])) for r in raw_rows]
        else:
            assert request['url'] == 'https://www.szse.cn/api/report/ShowReport'
            assert request['params']['SHOWTYPE'] == 'xlsx' and request['params']['TABKEY'] == 'tab1'
            frame = pd.read_excel(BytesIO((first / 'response.bin').read_bytes()), dtype={'A股代码':str})
            assert frame['板块'].isin(['主板', '创业板']).all()
            reconstructed = [dict(symbol='sz'+r['A股代码'], name=r['A股简称'], exchange=market,
                                  board=r['板块'], listing_date=str(pd.Timestamp(r['A股上市日期']).date()),
                                  reason=reason(r['A股简称']) if r['板块'] == '主板' else 'EXCLUDED_BOARD')
                             for r in frame.to_dict('records')]
        assert len({r['symbol'] for r in reconstructed}) == len(reconstructed)
        assert all(r['listing_date'] <= spec['day'] for r in reconstructed)
        assert reconstructed == read(jobs[market]['roster'])
        assert sha(jobs[market]['roster']) == jobs[market]['roster_sha256']
        assert len(reconstructed) == jobs[market]['rows']
        listings.extend(reconstructed)
    assert len({r['symbol'] for r in listings}) == len(listings)
    risk = []
    paths = sorted((directory / 'risk/http').glob('*/request.json'), key=lambda p:int(p.parent.name))
    total = None
    for page, path in enumerate(paths,1):
        request, payload = read(path), read(path.with_name('response.bin'))
        assert request['url'] == 'https://40.push2.eastmoney.com/api/qt/clist/get'
        assert request['params']['fs'] == 'm:0 f:4,m:1 f:4'
        assert int(request['params']['pn']) == page and request['params']['pz'] == '100'
        assert payload['rc'] == 0
        data = payload['data']
        if total is None:
            total = data['total']
        assert data['total'] == total
        rows = data['diff']
        if isinstance(rows,dict):
            rows = list(rows.values())
        assert len(rows) == min(100,total-(page-1)*100)
        for r in rows:
            assert r['f13'] in (0,1) and reason(r['f14']) == 'RISK_OR_EXIT_NAME'
            risk.append(dict(symbol=('sh' if r['f13'] == 1 else 'sz')+r['f12'],name=r['f14']))
    assert len(risk) == len({r['symbol'] for r in risk}) == total == jobs['risk']['rows']
    assert risk == read(jobs['risk']['risk']) and sha(jobs['risk']['risk']) == jobs['risk']['risk_sha256']
    risk_ids = {r['symbol'] for r in risk}
    main = [r for r in listings if r['board'] == '主板']
    disagreements = [r['symbol'] for r in main if (r['reason'] == 'RISK_OR_EXIT_NAME') != (r['symbol'] in risk_ids)]
    universe = []
    for row in sorted(listings,key=lambda r:r['symbol']):
        one = dict(row, provider_risk_member=row['symbol'] in risk_ids)
        if one['reason'] is None and one['provider_risk_member']:
            one['reason'] = 'PROVIDER_RISK_BOARD'
        universe.append(one)
    eligible = [r['symbol'] for r in universe if r['reason'] is None]
    original = read('reports_v3/asr_v53/tencent_forward/2026-11-13/universe.json')
    original_ids = sorted(r['symbol'] for r in original if r['reason'] is None)
    benchmark = directory / 'benchmark_eastmoney/http/01'
    request, payload = read(benchmark / 'request.json'), read(benchmark / 'response.bin')
    assert request['params']['secid'] == '1.000300' and request['params']['fqt'] == '0'
    assert payload['rc'] == 0 and payload['data']['code'] == '000300' and payload['data']['market'] == 1
    cells = [r.split(',') for r in payload['data']['klines']]
    expected = pd.DataFrame([r[:7] for r in cells], columns=['date','open','close','high','low','volume','amount'])
    for col in expected.columns[1:]:
        expected[col] = pd.to_numeric(expected[col], errors='raise')
    actual = pd.read_parquet(jobs['benchmark_eastmoney']['benchmark'])
    pd.testing.assert_frame_equal(actual,expected,check_exact=True)
    assert sha(jobs['benchmark_eastmoney']['benchmark']) == jobs['benchmark_eastmoney']['benchmark_sha256']
    assert expected.date.iloc[-1] == spec['day'] and expected.date.is_monotonic_increasing and not expected.date.duplicated().any()
    assert np.isfinite(expected.iloc[:,1:].to_numpy()).all()
    clocks_body = (directory / 'clocks/http/01/response.bin').read_bytes().decode('gb18030')
    parsed = re.findall(r'var\s+hq_str_(sh000300|sz399001)="([^"\r\n]*)";',clocks_body)
    clocks = {}
    observed = datetime.fromisoformat(read(directory / 'clocks/http/01/receipt.json')['finished_at'])
    assert len(parsed) == 2 and len({r[0] for r in parsed}) == 2
    for symbol, value in parsed:
        cells = value.split(',')
        stamp = datetime.fromisoformat(cells[30]+'T'+cells[31]).replace(tzinfo=LOCAL)
        assert stamp.date().isoformat() == spec['day'] and stamp.time() >= time(15)
        assert stamp <= observed+timedelta(seconds=5)
        clocks[symbol] = stamp.isoformat()
    assert clocks == jobs['clocks']['clocks']
    write_json(public / 'current_universe.json', universe)
    output = dict(status='PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING',verifier_sha256=sha(Path(__file__)),
                  summary_sha256=sha(public / 'summary.json'),day=spec['day'],http_requests=len(http),
                  exchange_rows=len(listings),main_board_rows=len(main),main_name_exclusions=dict(Counter(r['reason'] for r in main if r['reason'])),
                  provider_risk_rows=len(risk),provider_risk_in_main=len(risk_ids & {r['symbol'] for r in main}),
                  risk_disagreements=disagreements,eligible_symbols=len(eligible),
                  identical_to_prior_fixed_eligible_pool=eligible == original_ids,
                  added_to_prior=sorted(set(eligible)-set(original_ids)),removed_from_prior=sorted(set(original_ids)-set(eligible)),
                  current_universe=str((public / 'current_universe.json').relative_to(ROOT)),current_universe_sha256=sha(public / 'current_universe.json'),
                  benchmark_sessions=len(expected),clocks=clocks,
                  current_snapshot_crosschecked=True,szse_file_completeness_independently_certified=False,
                  historical_st_complete=False,historical_pit_complete=False,new_full_pool_signal_days=0,qualified_win_rate=None)
    write_json(public / 'context_audit.json', output)
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1])
