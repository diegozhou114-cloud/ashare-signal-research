"""Cross-check a sealed cohort's raw opening-price legs against two public sources."""
from collections import Counter
from datetime import datetime
from decimal import Decimal
import subprocess
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_akshare_v80 import target_window
from asr_four_model_forward_v86 import MODELS
from asr_quote_eval_v81 import calendar_extension, stamp
from asr_signal_audit_v87 import committed
from collect_public_tencent_openings import BASE_URL, BATCH_SIZE, BENCHMARK, quote_rows, roster
from evaluate_public_opening_snapshot import openings
from run_cash_conservation_v139 import ROOT, read, sha, write


def tencent_prices(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    directory = ROOT / spec['data_directory']
    receipt = read(directory / 'result.json')
    assert receipt['day'] == spec['day'] and receipt['protocol_sha256'] == sha(protocol)
    assert receipt['active_benchmark'] and not receipt['bad_batches']
    symbols = roster(spec)
    replies = sorted((directory / 'http').glob('*/receipt.json'))
    groups = [symbols[i:i+BATCH_SIZE] for i in range(0, len(symbols), BATCH_SIZE)]
    output = {}
    for file, group in zip(replies, groups, strict=True):
        metadata = read(file)
        assert metadata['url'] == BASE_URL + ','.join(group) and metadata['ok']
        data = file.with_name('response.bin')
        assert sha(data) == metadata['response_sha256']
        output.update(quote_rows(data.read_bytes(), group, spec['day'],
                                 datetime.fromisoformat(metadata['finished_at'])))
    assert len(replies) == receipt['requests'] and len(symbols) == receipt['requested']
    assert sha(receipt['bars_file']) == receipt['bars_sha256'] and output == read(receipt['bars_file'])
    assert len(output) == receipt['known'] and BENCHMARK in output
    return {k[2:]: Decimal(value['open']) for k, value in output.items() if k != BENCHMARK}, receipt


def evaluate(spec, day, prices, sessions, historical, inventory):
    signal_file = spec['signal']
    committed(signal_file)
    signal = read(signal_file)
    signal_day = signal.get('signal_date', signal.get('day'))
    calendar_extension(signal['benchmark_sessions'], sessions[:-1])
    window = target_window(signal_day, sessions, spec['hold_sessions'])
    assert window['exit_date'] == day
    entry = window['entry_date']
    seal = subprocess.check_output(['git', 'log', '--diff-filter=A', '-1', '--format=%cI', '--', signal_file],
                                   cwd=ROOT, text=True).strip()
    assert stamp(signal['generated_at']) <= stamp(seal) < stamp(entry+'T09:30:00+08:00')
    model_picks = {}
    for model in MODELS:
        ranking = signal['rankings'][model]
        file = ROOT / ranking['file']
        committed(ranking['file'])
        assert sha(file) == ranking['sha256']
        scored = (pd.read_parquet(file, columns=['symbol']) if file.suffix == '.parquet'
                  else pd.read_csv(file, usecols=['symbol']))
        model_picks[model] = scored.symbol.head(20).tolist()
        assert len(set(model_picks[model])) == 20
    values, quality = {}, Counter()
    for symbol in set().union(*map(set, model_picks.values())):
        raw = historical.get(symbol)
        first, second = (source.get(symbol[2:]) for source in prices)
        if first is None or second is None or not raw or not raw['ok']:
            quality['missing_source_or_entry'] += 1
            continue
        if first != second:
            quality['source_disagreement'] += 1
            continue
        file = ROOT / raw['bars']
        assert sha(file) == raw['bars_sha256'] == inventory[str(file.relative_to(ROOT))]
        bars = pd.read_parquet(file, columns=['date','raw_open'])
        match = bars.loc[bars.date.eq(entry), 'raw_open']
        if len(match) != 1:
            quality['missing_source_or_entry'] += 1
            continue
        values[symbol] = float(first / Decimal(str(match.iloc[0])) - 1)
        quality['matched'] += 1
    models = {}
    for model, picks in model_picks.items():
        known = [values[symbol] for symbol in picks if symbol in values]
        models[model] = dict(matched_legs=len(known), mean_raw_open_return=sum(known)/20 if len(known)==20 else None)
    return dict(signal_day=signal_day, window=window, coverage=dict(quality), models=models)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    day = spec['day']
    tencent, receipt = tencent_prices(spec['tencent_protocol'])
    sina, source = openings('sina', spec['sina'], day)
    assert receipt['day'] == source['day'] == day
    audit = read(spec['prior_audit'])
    inventory = read(spec['prior_inventory'])
    assert sha(spec['prior_inventory']) == audit['source_hashes_sha256']
    assert sha(spec['prior_manifest']) == inventory[spec['prior_manifest']]
    histories = {row['symbol']:row for row in read(spec['prior_manifest'])['records']}
    assert audit['benchmark_sessions'][-1] < day
    sessions = audit['benchmark_sessions'] + [day]
    out = [evaluate(cohort, day, (sina,tencent), sessions, histories, inventory) for cohort in spec['cohorts']]
    target = ROOT / spec['report']
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(day=day, checked_at=utcnow(), protocol_sha256=sha(protocol),
        tencent_symbol_quotes=len(tencent), sina_symbol_quotes=len(sina), cohorts=out,
        fees_included=False, qualified_win_rate=None))
    print(out, flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
