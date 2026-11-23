"""Read-only source-to-ranking audit for newly sealed v86 four-model signals."""
from collections import Counter
from datetime import datetime, time, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd

import asr_four_model_forward_v86 as forward
from asr_forward_v53 import feature_row, name_reason, normalize_pair
from asr_quote_eval_v81 import bound_context, stamp

ROOT = Path(__file__).resolve().parent
LOCAL = ZoneInfo('Asia/Shanghai')
PROTOCOL = 'research/asr_v87_signal_audit.json'
PROVIDERS = ('akshare_eastmoney', 'akshare_sina')
HOSTS = {'akshare_eastmoney': {'push2his.eastmoney.com'},
         'akshare_sina': {'finance.sina.com.cn', 'stock.finance.sina.com.cn'}}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def path(value):
    result = (ROOT / value).resolve()
    result.relative_to(ROOT.resolve())
    return result


def sha(value):
    return hashlib.sha256(path(value).read_bytes()).hexdigest()


def read(value):
    return json.loads(path(value).read_text())


def add(evidence, value, digest=None):
    file = path(value)
    actual = sha(file)
    require(digest is None or digest == actual, 'Changed evidence: ' + str(value))
    evidence[str(file.relative_to(ROOT.resolve()))] = actual
    return file


def committed(value, commit='HEAD'):
    file = path(value); relative = str(file.relative_to(ROOT.resolve()))
    require(file.read_bytes() == subprocess.check_output(['git', 'show', commit + ':' + relative], cwd=ROOT),
            'Uncommitted audit input: ' + relative)


def clock(value, day, earliest=None, latest=None):
    value = stamp(value); local = value.astimezone(LOCAL)
    require(local.date().isoformat() == day and local.weekday() < 5 and local.time() >= time(15, 10),
            'Evidence outside actual after-close day')
    require((earliest is None or value >= earliest) and (latest is None or value <= latest), 'Evidence clock out of order')
    return value


def factors(text, symbol):
    match = re.match(r'\s*(?:var\s+)?' + re.escape(symbol) + r'hfq\s*=\s*', text)
    require(match is not None, 'Factor identity mismatch')
    value, end = json.JSONDecoder().raw_decode(text, match.end())
    require(re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*', text[end:]) is not None, 'Executable factor trailer')
    rows = []
    for row in value['data']:
        if isinstance(row, dict):
            require(set(row) == {'d', 'f'}, 'Unknown factor fields')
            day, factor = row['d'], row['f']
        else:
            require(isinstance(row, list) and len(row) == 2, 'Unknown factor shape')
            day, factor = row
        require(datetime.fromisoformat(day).date().isoformat() == day, 'Noncanonical factor date')
        rows.append((day, float(factor)))
    result = pd.DataFrame(rows, columns=['date', 'factor']).sort_values('date').reset_index(drop=True)
    require(not result.empty and not result.date.duplicated().any() and np.isfinite(result.factor).all()
            and result.factor.gt(0).all(), 'Invalid factors')
    return result


def canonical(raw, events, day):
    require(not raw.empty and raw.date.is_monotonic_increasing and not raw.date.duplicated().any()
            and raw.date.le(day).all(), 'Invalid raw dates')
    aligned = pd.merge_asof(pd.DataFrame({'date':pd.to_datetime(raw.date)}),
        events.assign(date=pd.to_datetime(events.date)).sort_values('date'), on='date', direction='backward')
    require(aligned.factor.notna().all(), 'No as-of factor; backward filling forbidden')
    result = raw.copy(); result['adjust_factor'] = aligned.factor.to_numpy()
    for col in ('open', 'close', 'high', 'low'):
        prices = pd.to_numeric(raw['raw_' + col], errors='raise').to_numpy()
        require(np.isfinite(prices).all() and (prices > 0).all(), 'Invalid source prices')
        result[col] = np.multiply(prices, aligned.factor.to_numpy())
    return result


def http_rows(directory, provider, symbol, day, earliest, latest, evidence, successful=True):
    files = sorted(directory.glob('http/*/request.json'))
    require(len(files) <= (2 if provider == PROVIDERS[0] else 5), 'Provider request limit exceeded')
    rows = []
    for number, file in enumerate(files, 1):
        request = read(add(evidence, file)); url = request['url']; parsed = urlparse(url)
        require(request['sequence'] == number and request['method'].upper() == 'GET'
                and parsed.hostname in HOSTS[provider] and parsed.scheme == 'https', 'Unexpected provider request')
        started = clock(request['started_at'], day, earliest, latest)
        receipt_file = file.with_name('receipt.json')
        if not receipt_file.exists():
            require(not successful and (directory / 'deadline.json').exists(), 'Missing successful HTTP receipt')
            continue
        receipt = read(add(evidence, receipt_file))
        require(all(receipt.get(k) == v for k,v in request.items()), 'Request/receipt mismatch')
        clock(receipt['finished_at'], day, started, latest)
        require(receipt['retries'] == receipt['redirects_followed'] == 0, 'Unregistered retry or redirect')
        response = file.with_name('response.bin')
        if response.exists():
            add(evidence, response, receipt['response_sha256'])
        if successful:
            require(receipt['ok'] and receipt['http_status'] == 200 and response.exists(), 'Invalid selected HTTP response')
        rows.append(dict(request=request, receipt=receipt, file=response))
    return rows, len(files)


def validated_pair(raw, adjusted, day):
    require(np.array_equal(raw.amount, adjusted.amount), 'Raw/hfq amounts differ')
    result = normalize_pair(raw, adjusted, day)
    shares = result.volume * 100
    valid = result.amount.between(result.raw_low * (shares - 100).clip(lower=0) * .99,
                                  result.raw_high * (shares + 100) * 1.01)
    require((valid & result.amount.gt(0)).where(shares.gt(0), result.amount.eq(0)).all(), 'Source volume/amount units disagree')
    return result


def raw_pair(rows, provider, symbol, start, end):
    if provider == PROVIDERS[0]:
        require(len(rows) == 2, 'Selected Eastmoney pair requires exactly two responses')
        frames, names = {}, []
        for row in rows:
            request, payload = row['request'], json.loads(row['file'].read_bytes())
            params = request['params']; adjustment = params['fqt']
            require(params['secid'] == ('1.' if symbol.startswith('sh') else '0.') + symbol[2:]
                    and params['klt'] == '101' and params['beg'] == start.replace('-', '')
                    and params['end'] == end.replace('-', '') and adjustment in ('0', '2')
                    and adjustment not in frames, 'Wrong raw pair request identity/window')
            data = payload['data']
            require(payload['rc'] == 0 and data['code'] == symbol[2:]
                    and data['market'] == int(symbol.startswith('sh')), 'Raw pair payload identity mismatch')
            cells = [line.split(',')[:7] for line in data['klines']]
            frame = pd.DataFrame(cells, columns=['date','open','close','high','low','volume','amount'])
            for col in frame.columns[1:]: frame[col] = pd.to_numeric(frame[col], errors='raise')
            require(frame.date.between(start, end).all(), 'Source date outside requested window')
            frames[adjustment] = frame; names.append(data['name'])
        require(len(set(names)) == 1, 'Raw/hfq current names differ')
        return validated_pair(frames['0'], frames['2'], end), names[0]
    require(provider == PROVIDERS[1] and len(rows) == 5, 'Selected Sina pair requires five responses')
    histories = [r for r in rows if '/hisdata_klc2/' in r['request']['url']]
    factor_rows = [r for r in rows if urlparse(r['request']['url']).path.endswith('/hfq.js')]
    require(len(histories) == 2 and len(factor_rows) == 1, 'Missing Sina history/factors')
    encoded = []
    for row in histories:
        text = row['file'].read_text()
        match = re.match(r'\s*var\s+KLC_K2_' + re.escape(symbol) + r'\s*=\s*', text)
        require(match is not None and '/company/' + symbol + '/' in row['request']['url'], 'Sina history identity mismatch')
        value, finish = json.JSONDecoder().raw_decode(text, match.end())
        require(isinstance(value, str) and bool(value) and re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*', text[finish:]) is not None,
                'Invalid Sina encoded history')
        encoded.append(value)
    require(encoded[0] == encoded[1], 'Sina raw/hfq history changed')
    from akshare.stock import stock_zh_a_sina as sdk
    # Only the locally frozen decoder executes; remote assignment text is parsed.
    js = sdk.py_mini_racer.MiniRacer()
    try:
        js.eval(sdk.hk_js_decode); decoded = pd.DataFrame(js.call('d', encoded[0]))
    finally:
        js.close()
    source = decoded[['date','open','close','high','low','volume','amount']].copy()
    source['date'] = pd.to_datetime(source.date).dt.strftime('%Y-%m-%d')
    source = source[source.date.between(start, end)].reset_index(drop=True)
    for col in source.columns[1:]: source[col] = pd.to_numeric(source[col], errors='raise')
    source['volume'] /= 100
    events = factors(factor_rows[0]['file'].read_text(), symbol)
    aligned = pd.merge_asof(pd.DataFrame({'date':pd.to_datetime(source.date)}),
        events.assign(date=pd.to_datetime(events.date)), on='date', direction='backward')
    require(aligned.factor.notna().all(), 'Sina factors do not cover source history')
    raw, adjusted = source.copy(), source.copy()
    for col in ('open','close','high','low'):
        raw[col] = source[col].round(2); adjusted[col] = (source[col] * aligned.factor).round(2)
    return validated_pair(raw, adjusted, end), None


def ranked(panel, bundles, original_features, candidate_features):
    require(set(bundles) == set(forward.MODELS), 'Four original models required')
    require(all(panel[c].dtype == np.dtype('float32') for c in original_features), 'Input precision changed')
    result = {}
    for name in forward.MODELS:
        features = candidate_features if name == forward.MODELS[-1] else original_features
        require(list(bundles[name]['features']) == features, 'Model schema changed')
        scores = np.asarray(bundles[name]['model'].predict(panel[features]), dtype=np.float64)
        require(scores.shape == (len(panel),) and np.isfinite(scores).all(), 'Invalid model scores')
        order = np.lexsort((panel.symbol.to_numpy(), -scores))
        result[name] = panel[['date','symbol','turnover20']].assign(score=scores).iloc[order].reset_index(drop=True)
    return result


def live_source(record, spec, directory, evidence, unavailable, invalid_counts, generated):
    symbol = record['symbol']; live = directory / 'live'
    saved = read(add(evidence, live / 'canonical' / symbol / 'result.json'))
    require(record == dict(saved, source_mode='ASRDataClient') and saved['ok'], 'Canonical receipt changed')
    require(saved['start'] == spec['history_start'] and saved['end'] == spec['day']
            and saved['factor_provider'] == 'akshare_sina'
            and saved['adjustment'] == 'raw_OHLC_times_asof_unrounded_Sina_hfq_factor', 'Canonical source contract changed')
    vendor = live / 'vendor' / symbol
    route = read(add(evidence, vendor / 'route.json'))
    require(route['symbol'] == symbol and route['ok'] and route['whole_pair_from_one_provider'], 'Invalid provider route')
    selected, rows, calls = None, None, 0
    # Replay routing state without starting SDK workers or making any requests.
    position = 0
    for provider in PROVIDERS:
        require(position < len(route['attempts']), 'Missing provider attempt')
        attempt = route['attempts'][position]; position += 1
        require(attempt['provider'] == provider, 'Provider order changed')
        if provider in unavailable:
            require(attempt == dict(provider=provider, skipped=True, reason=unavailable[provider]), 'Wrong circuit skip')
            continue
        worker = vendor / provider
        request = read(add(evidence, worker / 'worker_request.json'))
        require(request == dict(directory=str(worker.resolve()), provider=provider, symbol=symbol,
                               start=spec['history_start'], end=spec['day']), 'Wrong worker request')
        if attempt.get('error_type') == 'HARD_DEADLINE':
            require(attempt == read(add(evidence, worker / 'deadline.json')) and attempt['child_reaped'], 'Invalid deadline receipt')
        elif (worker / 'result.json').exists():
            require(attempt == read(add(evidence, worker / 'result.json')), 'Provider result changed')
        else:
            require(attempt.get('error_type') == 'WORKER_EXIT', 'Missing provider result')
        current_rows, count = http_rows(worker, provider, symbol, spec['day'], stamp(spec['registered_at']), generated,
                                        evidence, successful=attempt['ok'])
        calls += count
        if attempt['ok']:
            selected, rows = attempt, current_rows
            invalid_counts[provider] = 0
            break
        if attempt['category'] == 'UNAVAILABLE':
            unavailable[provider] = attempt.get('error_type', 'UNAVAILABLE')
        else:
            invalid_counts[provider] += 1
            if invalid_counts[provider] >= 3: unavailable[provider] = 'THREE_INVALID_PAIRS'
    require(position == len(route['attempts']) and selected is not None
            and route['selected_provider'] == selected['provider'] == saved['raw_provider']
            and route['unavailable_for_remainder_of_run'] == unavailable, 'Routing state changed')
    raw, name = raw_pair(rows, selected['provider'], symbol, spec['history_start'], spec['day'])
    raw_path = add(evidence, selected['bars'], selected['bars_sha256'])
    pd.testing.assert_frame_equal(pd.read_parquet(raw_path), raw, check_dtype=False, check_exact=True)
    require(saved['raw_source_sha256'] == selected['bars_sha256'] and saved['provider_name'] == name, 'Raw provenance changed')
    origin = saved['factor_origin']
    if origin == 'SAME_SINA_RESPONSE_SET':
        require(selected['provider'] == 'akshare_sina', 'Factor response requires Sina raw source')
        factor_file = next(r['file'] for r in rows if urlparse(r['request']['url']).path.endswith('/hfq.js'))
    elif origin == 'NEW_BOUNDED_SINA_FACTOR_CALL':
        worker = live / 'factors' / symbol
        result = read(add(evidence, worker / 'result.json'))
        require(result['ok'] and result['symbol'] == symbol, 'Invalid factor worker')
        factor_rows, count = http_rows(worker, 'akshare_sina', symbol, spec['day'], stamp(spec['registered_at']), generated, evidence)
        require(count == 1 and len(factor_rows) == 1, 'Factor request count changed')
        calls += count; factor_file = factor_rows[0]['file']
        require(factor_file.resolve() == path(result['source_response']), 'Factor source path changed')
        add(evidence, factor_file, result['source_response_sha256'])
        exported = pd.read_parquet(add(evidence, result['factors'], result['factors_sha256']))
        pd.testing.assert_frame_equal(exported, factors(factor_file.read_text(), symbol), check_exact=True)
    else:
        require(origin == 'REGISTERED_SAME_DATE_CACHE' and spec.get('factor_profile'), 'Unregistered factor origin')
        profile = read(add(evidence, spec['factor_profile'])); committed(spec['factor_profile'])
        summary_path = profile['report_directory'] + '/summary.json'; summary = read(add(evidence, summary_path))
        committed(summary_path)
        require(profile['end'] == spec['day'] and summary['source_complete']
                and summary['spec_sha256'] == sha(spec['factor_profile']), 'Stale/unsealed factor cache')
        matching = [r for r in summary['records'] if r['symbol'] == symbol]
        require(len(matching) == 1, 'Missing/duplicate cached factor identity')
        factor_file = add(evidence, matching[0]['source_response'], matching[0]['source_response_sha256'])
        exported = pd.read_parquet(add(evidence, matching[0]['factors'], matching[0]['factors_sha256']))
        pd.testing.assert_frame_equal(exported, factors(factor_file.read_text(), symbol), check_exact=True)
        factor_http = factor_file.parent
        # Cached factor responses still need an actual same-date bounded receipt.
        factor_rows, count = http_rows(factor_http.parent.parent, 'akshare_sina', symbol, spec['day'], None, generated, evidence)
        require(any(r['file'].resolve() == factor_file for r in factor_rows), 'Cached factor HTTP response missing')
    require(urlparse(read(factor_file.with_name('request.json'))['url']).path == '/realstock/company/' + symbol + '/hfq.js',
            'Wrong factor endpoint identity')
    require(sha(factor_file) == saved['factor_source_sha256'] and calls <= 7, 'Factor hash or request budget changed')
    expected = canonical(raw, factors(factor_file.read_text(), symbol), spec['day'])
    actual = pd.read_parquet(add(evidence, saved['bars'], saved['bars_sha256']))
    pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=True)
    require(saved['rows'] == len(actual), 'Canonical row count changed')
    return actual, name, calls


def rebuild_panel(rows, eligible, spec, directory, evidence, generated):
    require([r['symbol'] for r in rows] == [r['symbol'] for r in eligible] and all(r['ok'] for r in rows),
            'Incomplete original source identity denominator')
    cache = forward.load_cache(spec, [r['symbol'] for r in eligible])
    unavailable, invalid = {}, {p:0 for p in PROVIDERS}
    parts, exclusions, calls, modes = [], [], 0, Counter()
    if cache is not None:
        cache_spec = read(add(evidence, spec['canonical_cache']['protocol']))
        for name in ('summary.json', 'source_and_model_audit.json'):
            add(evidence, cache_spec['report_directory'] + '/' + name)
    for row, identity in zip(rows, eligible):
        symbol = row['symbol']; modes[row['source_mode']] += 1
        if cache is not None:
            require(row == dict(cache[symbol], source_mode='SAME_DATE_CAPTURE_CACHE'), 'Changed audited canonical cache row')
            bars = pd.read_parquet(add(evidence, row['bars'], row['bars_sha256'])); provider_name = row['provider_name']
        else:
            require(row['source_mode'] == 'ASRDataClient', 'Unexpected source mode')
            bars, provider_name, count = live_source(row, spec, directory, evidence, unavailable, invalid, generated)
            calls += count
        values, reason = feature_row(bars, spec['day'])
        reason = name_reason(identity['name']) or (name_reason(provider_name) if provider_name is not None else None) or reason
        if reason:
            exclusions.append(dict(symbol=symbol, reason=reason))
        else:
            values['date'], values['symbol'], values['turnover20'] = spec['day'], symbol, float(bars.amount.tail(20).mean())
            parts.append(values)
    require(bool(parts), 'No eligible feature rows')
    panel = pd.concat(parts, ignore_index=True).sort_values('symbol').reset_index(drop=True)
    require(not panel.symbol.duplicated().any() and set(panel.symbol).isdisjoint(r['symbol'] for r in exclusions)
            and set(panel.symbol) | {r['symbol'] for r in exclusions} == {r['symbol'] for r in rows}, 'Candidate/exclusion partition changed')
    return panel, exclusions, calls, dict(modes)


def verify(protocol):
    committed(PROTOCOL); audit_rules = read(PROTOCOL)
    evidence = {}
    for file, digest in audit_rules['frozen_sha256'].items(): add(evidence, file, digest)
    spec, registry = forward.load_profile(protocol)
    add(evidence, protocol); add(evidence, forward.REGISTRY)
    directory, public, _ = forward.paths(spec['day'])
    target = public / 'signal_audit_v87.json'
    require(not target.exists(), 'Signal audit already reserved')
    signal = read(add(evidence, spec['signal'])); committed(spec['signal'])
    require(signal['phase'] == forward.PHASE and signal['signal_date'] == spec['day']
            and signal['protocol'] == protocol and signal['protocol_sha256'] == sha(protocol)
            and signal['registry_sha256'] == sha(forward.REGISTRY), 'Changed signal protocol identity')
    committed(protocol, signal['registration_commit'])
    now = datetime.now(timezone.utc)
    generated = clock(signal['generated_at'], spec['day'], stamp(spec['registered_at']), now)
    require(stamp(audit_rules['registered_at']) <= stamp(spec['registered_at']), 'Signal predates live audit registration')
    eligible, benchmark, context_audit = forward.current_context(spec)
    _, _, bench, context_evidence = bound_context(dict(day=spec['day'], context_protocol=spec['context_protocol'],
                                                     frozen_sha256=spec['frozen_sha256']))
    for file, digest in context_evidence.items(): add(evidence, file, digest)
    add(evidence, bench['file'], bench['sha256'])
    for file, digest in spec['frozen_sha256'].items(): add(evidence, file, digest)
    context_spec = read(spec['context_protocol'])
    context_summary = read(context_spec['report_directory'] + '/summary.json')
    clock(context_summary['finished_at'], spec['day'], latest=stamp(spec['registered_at']))
    require(signal['requested'] == len(eligible) and signal['source_complete']
            and signal['benchmark_sessions'] == benchmark.date.tolist() and benchmark.date.iloc[-1] == spec['day']
            and signal['quote_clocks'] == context_audit['clocks']
            and signal['current_universe'] == context_audit['current_universe']
            and signal['current_universe_sha256'] == context_audit['current_universe_sha256'], 'Changed current context')
    sources = read(add(evidence, signal['sources_file'], signal['sources_sha256'])); committed(signal['sources_file'])
    panel, exclusions, calls, modes = rebuild_panel(sources, eligible, spec, directory, evidence, generated)
    saved_panel = pd.read_parquet(add(evidence, signal['common_input']['file'], signal['common_input']['sha256']))
    pd.testing.assert_frame_equal(saved_panel, panel, check_exact=True)
    require(len(panel) == signal['candidates'] and exclusions == read(add(evidence, public / 'feature_exclusions.json'))
            and dict(Counter(r['reason'] for r in exclusions)) == signal['feature_exclusion_counts'], 'Changed candidate/exclusion evidence')
    models = {n:joblib.load(add(evidence, file, registry['frozen_sha256'][file])) for n,file in spec['models'].items()}
    rankings = ranked(panel, models, registry['original_features'], registry['candidate_features'])
    require(set(signal['rankings']) == set(forward.MODELS), 'Missing model ranking')
    for name, expected in rankings.items():
        item = signal['rankings'][name]
        require(item['common_input_sha256'] == signal['common_input']['sha256']
                and item['model_sha256'] == registry['frozen_sha256'][spec['models'][name]], 'Ranking weight/input mismatch')
        actual = pd.read_csv(add(evidence, item['file'], item['sha256'])); committed(item['file'])
        pd.testing.assert_frame_equal(actual, expected, check_exact=False, rtol=1e-14, atol=1e-14)
        top = pd.read_csv(add(evidence, public / (name + '_top20.csv'))); committed(public / (name + '_top20.csv'))
        pd.testing.assert_frame_equal(top, expected.head(20), check_exact=False, rtol=1e-14, atol=1e-14)
    live = directory / 'live'
    actual_calls = len(list(live.rglob('http/*/request.json')))
    require(calls == actual_calls == signal['new_http_requests'] <= spec['maximum_http_requests'], 'Unaccounted acquisition requests')
    for file in live.rglob('*'):
        if file.is_file(): add(evidence, file)
    for window, horizon in zip(signal['target_windows'], (1, 3, 5)):
        require(window == dict(horizon_sessions=horizon, status='WAIT_FUTURE_SESSIONS', entry_date=None,
                              exit_date=None, future_sessions_observed=0), 'Backfilled horizon window')
    require(len(signal['target_windows']) == 3 and signal['top_k'] == 20
            and signal['new_training_runs'] == signal['new_account_replays'] == 0 and not signal['model_promoted']
            and signal['qualified_win_rate'] is signal['whole_history_net_metrics'] is None, 'Changed research scope')
    output = dict(status='PASS_V87_FOUR_MODEL_SIGNAL_SOURCE_MATRIX_RANKINGS', verified_at=now.isoformat(),
        protocol=protocol, protocol_sha256=sha(protocol), signal=spec['signal'], signal_sha256=sha(spec['signal']),
        audit_protocol=PROTOCOL, audit_protocol_sha256=sha(PROTOCOL), source_modes=modes,
        requested=len(eligible), feature_rows=len(panel), excluded_rows=len(exclusions),
        raw_live_pairs_reconstructed=modes.get('ASRDataClient', 0),
        independently_audited_cache_rows_referenced=modes.get('SAME_DATE_CAPTURE_CACHE', 0),
        four_model_parity_rows={n:len(v) for n,v in rankings.items()}, capture_http_requests=calls,
        evidence_sha256=evidence, new_http_requests=0, new_training_runs=0, new_account_replays=0,
        historical_st_complete=False, historical_pit_complete=False, actual_execution_verified=False,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    with target.open('x') as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2, allow_nan=False); handle.write('\n')
    return target
