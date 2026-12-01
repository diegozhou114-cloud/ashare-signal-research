"""Verify and score a registered after-close capture for the four frozen models."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
import re
from urllib.parse import urlparse

import joblib
import pandas as pd
from pypdf import PdfReader

import asr_batch_market_data as batch
import asr_four_model_forward_v86 as forward
import asr_signal_audit_v146 as individual
from asr_eastmoney_pairs_v78 import write_json
from asr_forward_v53 import current_session
from asr_open_market_data import BAOSTOCK, normalize as normalize_baostock
from asr_signal_audit_v87 import add, canonical, clock, committed, factors, path, read, require, sha
from research.collect_sse_stock_suspensions import URL as SSE_URL, parameters as sse_parameters, rows_from_response
from research.collect_sse_daily_market_halts import parameters as market_halt_parameters, parse_page, whole_day_halts
from research.verify_daily_issuer_halt import verify as verify_issuer_day_halt
from research.verify_sse_opening_halt import verify_opening_halt


def verify_capture(protocol, expected, capture, report):
    committed(protocol)
    spec = read(protocol)
    day, start = spec['day'], spec['start']
    registration = clock(spec['registered_at'], day)
    now = datetime.now(timezone.utc)
    for file, digest in spec['frozen_sha256'].items():
        require(sha(file) == digest, 'Changed capture input: ' + file)
    for file, digest in expected['frozen_sha256'].items():
        require(sha(file) == digest, 'Changed verifier input: ' + file)
    require(expected['capture_protocol_sha256'] == sha(protocol), 'Wrong capture protocol')
    eligible, benchmark, context = forward.current_context(spec)
    symbols = sorted(row['symbol'] for row in eligible)
    require(symbols == spec['symbols'] and len(symbols) == spec['stocks'], 'Changed eligible universe')
    evidence = {}
    capture = path(capture)
    saved = read(add(evidence, capture / 'manifest.json'))
    rows = saved['records']
    require(saved['start'] == start and saved['end'] == day and saved['requested'] == len(symbols)
            and [r['symbol'] for r in rows] == symbols, 'Wrong capture dates or denominator')
    missing = {row['symbol']: row.get('reason') for row in rows if not row['ok']}
    require(saved['completed'] == len(symbols) - len(missing)
            and saved['source_complete'] == (not missing), 'Invalid source completeness')

    @lru_cache(maxsize=2)
    def tickflow_payload(directory):
        worker = read(add(evidence, directory / 'worker_request.json'))
        group = worker['symbols']
        require(worker['start'] == start and worker['end'] == day and 0 < len(group) <= batch.BATCH_SIZE
                and len(set(group)) == len(group) and set(group).issubset(symbols), 'Wrong TickFlow worker scope')
        request = read(add(evidence, directory / 'request.json'))
        require(request['url'] == batch.URL and request['params'] == batch.parameters(group, start, day),
                'Wrong TickFlow request parameters')
        started = clock(request['started_at'], day, registration, now)
        receipt = read(add(evidence, directory / 'result.json'))
        clock(receipt['finished_at'], day, started, now)
        require(receipt['available'] and receipt['http_status'] == 200, 'Invalid TickFlow receipt')
        wire = read(add(evidence, directory / 'response.bin', receipt['response_sha256']))['data']
        require(set(wire).issubset(map(batch.source_symbol, group)), 'Unexpected TickFlow identity')
        return wire, receipt['selected']

    for row in rows:
        symbol = row['symbol']
        if not row['ok']:
            continue
        provider = row['raw_provider']
        bar_file = path(row['bars'])
        root = bar_file.parents[2]
        require(bar_file == root / 'canonical' / symbol / 'bars.parquet'
                and row == read(add(evidence, bar_file.with_name('result.json')))
                and row['start'] == start and row['end'] == day
                and row['factor_provider'] == 'akshare_sina', 'Wrong canonical receipt for ' + symbol)
        raw_root = root
        if 'raw_capture_archive' in row:
            raw_root = path(row['raw_capture_archive'])
            require(raw_root == path(spec['data_directory']) and raw_root != root
                    and row['factor_origin'] == 'NEW_BOUNDED_SINA_FACTOR_CALL',
                    'Unexpected archived raw capture')
            original = read(add(evidence, raw_root / 'canonical' / symbol / 'result.json'))
            require(not original['ok'] and original['symbol'] == symbol and original['start'] == start
                    and original['end'] == day and original['raw_provider'] == provider
                    and str(original.get('error', '')).startswith(('Factor source unavailable', 'Factor source failed')),
                    'Unexpected original factor-only failure')
        factor_file = None
        if provider == batch.PROVIDER:
            matching = list((raw_root / 'tickflow').glob(f'*/{symbol}.parquet'))
            require(len(matching) == 1, 'Missing or duplicate TickFlow table')
            selected = matching[0]
            data, receipts = tickflow_payload(selected.parent)
            record = receipts[symbol]
            require(path(record['bars']) == selected and record['bars_sha256'] == row['raw_source_sha256'],
                    'Changed TickFlow table identity')
            raw = batch.normalize(data[batch.source_symbol(symbol)], start, day)
        else:
            vendor = raw_root / 'vendor' / symbol / provider
            record = read(add(evidence, vendor / 'result.json'))
            route_file = 'raw_fallback.json' if provider == BAOSTOCK else 'route.json'
            route = read(add(evidence, vendor.parent / route_file))
            require(route['selected_provider'] == provider and route['symbol'] == symbol
                    and record['symbol'] == symbol and record['ok'], 'Changed raw failover selection')
            if provider == BAOSTOCK:
                result = read(add(evidence, vendor / 'raw.json'))
                clock(result['started_at'], day, registration, now)
                clock(result['finished_at'], day, registration, now)
                require(result['symbol'] == symbol and result['adjustflag'] == '3'
                        and result['query_start'] == start and result['query_end'] == day
                        and result['error_code'] == '0', 'Wrong BaoStock raw request')
                frame = pd.DataFrame(result['rows'], columns=result['fields'])
                require(frame.code.eq(symbol[:2] + '.' + symbol[2:]).all(), 'Wrong BaoStock symbol')
                raw = normalize_baostock(frame, start, day)
            else:
                responses, _ = individual.http_rows(vendor, provider, symbol, day, registration, now, evidence)
                raw, name = individual.raw_pair(responses, provider, symbol, start, day)
                require(name == row['provider_name'], 'Wrong provider name')
                if provider == 'akshare_sina':
                    factor_file, = [r['file'] for r in responses
                                    if urlparse(r['request']['url']).path.endswith('/hfq.js')]
        require(record['bars_sha256'] == row['raw_source_sha256'] and raw.date.iloc[-1] == day
                and raw.date.between(start, day).all() and len(raw) == row['rows'], 'Wrong raw coverage or hash')
        pd.testing.assert_frame_equal(pd.read_parquet(add(evidence, record['bars'], record['bars_sha256'])),
                                      raw, check_dtype=False, check_exact=True)
        if factor_file is None:
            factor_dir = root / 'factors' / symbol
            responses, calls = individual.http_rows(factor_dir, 'akshare_sina', symbol, day, registration, now, evidence)
            require(calls == 1 and len(responses) == 1, 'Missing exact factor response')
            factor_file = responses[0]['file']
        require(urlparse(read(factor_file.with_name('request.json'))['url']).path ==
                '/realstock/company/' + symbol + '/hfq.js', 'Wrong factor identity')
        add(evidence, factor_file, row['factor_source_sha256'])
        rebuilt = canonical(raw, factors(factor_file.read_text(), symbol), day)
        pd.testing.assert_frame_equal(pd.read_parquet(add(evidence, bar_file, row['bars_sha256'])),
                                      rebuilt, check_dtype=False, check_exact=True)

    excluded = {}
    halt_rows = []
    if 'market_halts' in expected:
        item = expected['market_halts']
        committed(item['protocol'])
        plan = read(add(evidence, item['protocol']))
        observed = read(add(evidence, item['report']))
        require(plan['day'] == observed['day'] == day and observed['protocol_sha256'] == sha(item['protocol'])
                and observed['status'] == 'COMPLETE_OFFICIAL_SSE_DAILY_DIRECTORY'
                and 0 < len(observed['pages']) <= plan['maximum_pages'], 'Invalid official market halt directory')
        expected_total = None
        for n, packet in enumerate(observed['pages'], 1):
            require(packet['page'] == n and packet['params'] == market_halt_parameters(day, n)
                    and packet['url'] == SSE_URL and packet['http_status'] == 200, 'Changed market halt request')
            request_clock = clock(packet['started_at'], day, registration, now)
            clock(packet['finished_at'], day, request_clock, now)
            wire = add(evidence, packet['source_file'], packet['source_sha256'])
            total, part = parse_page(wire.read_bytes(), n)
            if expected_total is None:
                expected_total = total
            require(total == expected_total, 'Market halt total changed')
            halt_rows.extend(part)
        require(len(halt_rows) == expected_total and halt_rows == observed['rows'], 'Changed or incomplete halt directory')
        active = whole_day_halts(halt_rows, day)
        require(len(active) == observed['whole_day_main_board_count'], 'Changed whole-day halt count')
        excluded.update({symbol: row for symbol, row in active.items() if symbol in missing})
    for proof in expected.get('sse_opening_halts', []):
        symbol = proof['symbol']
        require(symbol in missing and symbol not in excluded, 'Unexpected SSE opening halt proof')
        excluded[symbol] = verify_opening_halt(proof, halt_rows, day, registration, now, evidence)
    for lookup in expected.get('halt_collections', []):
        protocol, collection = lookup['protocol'], lookup['collection']
        committed(protocol)
        plan = read(add(evidence, protocol))
        receipt = read(add(evidence, collection))
        tasks = {task['symbol']: task for task in plan['tasks']}
        require(plan['after_close_day'] == day and receipt['protocol_sha256'] == sha(protocol)
                and len(tasks) == len(receipt['results']) == receipt['maximum_requests'], 'Invalid SSE lookup')
        for entry in receipt['results']:
            symbol = entry['symbol']
            if not entry['ok'] or symbol not in missing:
                continue
            task = tasks[symbol]
            require(task['end'] == day and entry['params'] == sse_parameters(task)
                    and entry['url'] == SSE_URL and entry['http_status'] == 200, 'Invalid SSE lookup identity')
            began = clock(entry['started_at'], day, registration, now)
            clock(entry['finished_at'], day, began, now)
            wire = add(evidence, entry['source_file'], entry['source_sha256'])
            observed = rows_from_response(wire.read_bytes(), task)
            require(observed == entry['rows'], 'Changed SSE response rows')
            trade_date = day.replace('-', '')
            active = [row for row in observed if row['controlType'] == 'TR' and (
                (row['type'] == 'LSTP' and row['stopTime'] == 'WH'
                 and row['startStopDate'] == row['endStopDate'] == trade_date)
                or (row['type'] == 'LXTP' and row['startStopDate'] < trade_date and not row['endStopDate']))]
            if len(active) == 1:
                require(symbol not in excluded or excluded[symbol] == active[0], 'Conflicting SSE status proof')
                excluded[symbol] = active[0]
    if 'issuer_day_halt' in expected:
        item = expected['issuer_day_halt']
        if read(item['protocol'])['symbol'] in missing:
            symbol, identifier = verify_issuer_day_halt(item['protocol'],item['market_receipt'],day,
                                                       registration,now,evidence)
            excluded[symbol] = identifier
    for proof in expected.get('issuer_halts', []):
        symbol = proof['symbol']
        if symbol not in missing:
            continue
        require(symbol.startswith('sz') and symbol not in excluded, 'Duplicate or non-Shenzhen issuer status proof')
        catalog = read(add(evidence, proof['catalog']))
        require(catalog['symbol'] == symbol and catalog['directory_complete'] and catalog['query_end'] == day,
                'Incomplete issuer directory')
        anchor, = [row for row in catalog['rows'] if row['announcement_id'] == proof['announcement_id']]
        require(not any(row['announcement_id'] != anchor['announcement_id']
                        and row['published_date'] >= anchor['published_date']
                        and any(word in row['title'] for word in ('停牌', '复牌', '更正', '澄清'))
                        for row in catalog['rows']), 'Issuer continuation directory has an unresolved change')
        original = add(evidence, proof['original'])
        reader = PdfReader(original)
        cover = re.sub(r'\s+', '', reader.pages[0].extract_text())
        body = re.sub(r'\s+', '', reader.pages[proof['page'] - 1].extract_text())
        require('证券代码：' + symbol[2:] in cover and re.search(proof['continuation'], body),
                'Missing affirmative continued halt in issuer original')
        sessions = benchmark.date.tolist()
        span = sessions.index(day) - sessions.index(proof['continuation_day'])
        require(0 <= span < proof['maximum_sessions'], 'Issuer continuation cannot cover the observation day')
        status = read(add(evidence, proof['baostock']))
        clock(status['started_at'], day, registration, now)
        clock(status['finished_at'], day, registration, now)
        require(status['symbol'] == symbol and status['query_start'] <= day == status['query_end']
                and status['error_code'] == '0' and status['adjustflag'] == '3', 'Wrong BaoStock status query')
        row, = [dict(zip(status['fields'], cells, strict=True)) for cells in status['rows'] if cells[0] == day]
        require(row['date'] == day and row['code'] == 'sz.' + symbol[2:]
                and row['tradestatus'] == '0'
                and all(not row[field] or float(row[field]) == 0 for field in ('volume', 'amount')),
                'No affirmative same-day BaoStock no-trade status')
        excluded[symbol] = proof['announcement_id']
    require(set(excluded).issubset(missing), 'Exclusion would change a covered selection')
    unknown = sorted(set(missing) - set(excluded))
    directory = path(report)
    directory.mkdir(parents=True)
    report_data = dict(day=day, protocol=protocol, universe_count=len(symbols),
        verified_bars=len(symbols) - len(missing), excluded_whole_day_halts=sorted(excluded),
        unknown=unknown, evidence_files=len(evidence), benchmark_sessions=benchmark.date.tolist(),
        current_universe=context['current_universe'], current_universe_sha256=context['current_universe_sha256'],
        qualified_win_rate=None)
    write_json(directory / 'source_hashes.json', evidence)
    report_data['source_hashes_sha256'] = sha(directory / 'source_hashes.json')
    if not unknown:
        registry = forward.load_registry()
        require(spec['models'] == registry['models'], 'Changed model weights')
        models = {name: joblib.load(forward.checked(file, registry['frozen_sha256'][file]))
                  for name, file in spec['models'].items()}
        matrix, reasons = forward.feature_matrix([row for row in rows if row['ok']], eligible, day)
        rankings = forward.score_four(matrix, models, registry['original_features'], registry['candidate_features'])
        report_data['rankings'] = {}
        for name, frame in rankings.items():
            target = directory / (name + '.parquet')
            frame.to_parquet(target, index=False)
            report_data['rankings'][name] = dict(file=str(target.relative_to(forward.ROOT)), sha256=sha(target))
        report_data.update(candidates=len(matrix), feature_exclusions=dict(Counter(r['reason'] for r in reasons)))
        require(len(matrix) + len(reasons) + len(excluded) == len(symbols), 'Ranking denominator mismatch')
    generated = datetime.now(timezone.utc)
    current_session(day, generated)
    report_data.update(generated_at=generated.isoformat(), source_qualified=not unknown,
                       status='SEALED_FOUR_MODEL_BATCH_RANKINGS' if not unknown else 'INCOMPLETE_SOURCE_EVIDENCE')
    write_json(directory / 'verification.json', report_data)
    print({key: report_data[key] for key in ('status', 'universe_count', 'verified_bars')},
          'unresolved', len(unknown), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('verifier_protocol')
    arguments = parser.parse_args()
    committed(arguments.verifier_protocol)
    spec = read(arguments.verifier_protocol)
    verify_capture(spec['capture_protocol'], spec, spec['capture_directory'], spec['report_directory'])
