"""Match public market-wide opening snapshots to an archived signal locally."""
from collections import Counter
from datetime import time
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
import subprocess
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_akshare_v80 import current_context, target_window
from asr_forward_v53 import LOCAL
from asr_four_model_forward_v86 import MODELS
from asr_quote_eval_v81 import calendar_extension, stamp
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def openings(provider, directory, day):
    root = ROOT / directory
    result = read(root / 'result.json')
    table = root / 'quotes.parquet'
    assert result['ok'] and result['provider'] == provider and result['day'] == day
    assert sha(table) == result['bars_sha256']
    receipts = [read(file) for file in sorted(root.glob('[0-9][0-9][0-9].json'))]
    assert len(receipts) == result['requests'] > 0
    for receipt in receipts:
        assert sha(root / receipt['file']) == receipt['sha256']
        assert stamp(receipt['received_at']).astimezone(LOCAL).date().isoformat() == day
        assert parsedate_to_datetime(receipt['http_date']).astimezone(LOCAL).date().isoformat() == day
    frame = pd.read_parquet(table)
    assert len(frame) == result['rows'] and frame['代码'].is_unique
    valid = frame['今开'].gt(0) & frame['成交量'].gt(0)
    if provider == 'sina':
        valid &= frame['时间戳'].fillna('').between(time(9, 30).isoformat(), time(15, 2).isoformat())
    stocks = frame.loc[valid, ['代码', '今开']].copy()
    stocks['代码'] = stocks['代码'].str.removeprefix('sh').str.removeprefix('sz')
    return stocks.set_index('代码')['今开'].map(lambda price: Decimal(str(price))).to_dict(), result


def evaluate(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    entry, day = spec['entry'], spec['exit']
    signal_path = spec['signal']
    committed(signal_path)
    signal = read(signal_path)
    sealed = subprocess.check_output(['git', 'log', '--diff-filter=A', '-1', '--format=%cI', '--', signal_path],
                                      cwd=ROOT, text=True).strip()
    assert stamp(signal['generated_at']) <= stamp(sealed) < stamp(entry + 'T09:30:00+08:00')
    context = spec['prior_context']
    _, benchmark, _ = current_context(dict(day=read(context)['day'], context_protocol=context))
    sessions = benchmark.date.tolist()
    calendar_extension(signal['benchmark_sessions'], sessions)
    window = target_window(signal['signal_date'], sessions + [day], spec['hold_sessions'])
    assert (window['entry_date'], window['exit_date']) == (entry, day)

    sources, prices, picks = {}, {}, {}
    for provider, directory in spec['public_snapshots'].items():
        prices[provider], sources[provider] = openings(provider, directory, day)
    assert set(prices) == {'eastmoney', 'sina'}
    for model in MODELS:
        row = signal['rankings'][model]
        committed(row['file'])
        assert sha(row['file']) == row['sha256']
        picks[model] = pd.read_csv(ROOT / row['file']).symbol.head(20).tolist()
    union = sorted(set().union(*map(set, picks.values())))
    history = {row['symbol']:row for row in read(spec['entry_history'])}
    targets = {}
    for symbol in union:
        row = history[symbol]
        assert sha(row['bars']) == row['bars_sha256']
        frame = pd.read_parquet(row['bars'])
        raw, = frame.loc[frame.date.eq(entry), 'raw_open']
        first, second = (quotes.get(symbol[2:]) for quotes in prices.values())
        if first is None or second is None:
            status, value = 'MISSING_IN_PUBLIC_SNAPSHOT', None
        elif first != second:
            status, value = 'OPEN_SOURCE_DISAGREEMENT', None
        else:
            status, value = 'MATCHED_OPEN', float(first / Decimal(str(raw)) - 1)
        targets[symbol] = dict(status=status, raw_open_return=value)
    metrics = {}
    for model, symbols in picks.items():
        values = [targets[symbol]['raw_open_return'] for symbol in symbols]
        available = sum(value is not None for value in values)
        metrics[model] = dict(known_quotes=available,
                              mean_raw_open_return=sum(values) / len(values) if available == len(values) else None)
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    write(report, dict(status='LOCAL_PUBLIC_SNAPSHOT_OPENING_COMPARISON', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), window=window, requested_locally=len(union),
                       market_snapshot_sources=sources, coverage=Counter(r['status'] for r in targets.values()),
                       models=metrics, fees_included=False, qualified_win_rate=None))
    write(ROOT / Path(spec['local_targets']), targets)
    print(report, metrics)


if __name__ == '__main__':
    evaluate(sys.argv[1])
