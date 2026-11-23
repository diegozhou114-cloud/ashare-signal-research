"""Evaluate an archived pre-entry signal with independently recovered later quotes."""
from collections import Counter
from datetime import datetime, time
import subprocess
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_akshare_v80 import current_context
from asr_forward_v53 import LOCAL
from asr_four_model_forward_v86 import quote_metrics, signal_inputs
from asr_four_model_gate_v147 import scope_for, validated_audit
from asr_quote_eval_v81 import calendar_extension, quote_target, risk_vintage, stamp, target_window
from asr_signal_audit_v87 import committed, path, read, sha
from run_cash_conservation_v139 import ROOT, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest
    original = spec['signal_protocol']
    audit = validated_audit(original)
    scope = read(original)
    with scope_for(original):
        signal, rankings, symbols = signal_inputs(original)
    signal_file = scope['signal']
    first_commit = subprocess.check_output(
        ['git', 'log', '--diff-filter=A', '-1', '--format=%cI', '--', signal_file], cwd=ROOT, text=True).strip()
    coverage = read(spec['recovered_audit'])
    assert coverage['status'] == 'PASS_HISTORICAL_PROVIDER_BYTES_AND_CANONICAL_BARS'
    observations = []
    for ctx in spec['context_protocols']:
        day = read(ctx)['day']
        _, benchmark, screening = current_context(dict(day=day, context_protocol=ctx))
        observation = dict(day=day, observed_at=coverage['completed_at'], current_universe=screening['current_universe'])
        observations.append((ctx, observation, {}))
    sessions = benchmark.date.tolist()
    calendar_extension(signal['benchmark_sessions'], sessions)
    assert sessions[-1] == coverage['quote_session'] == '2026-11-20'
    window = target_window(signal['signal_date'], sessions, 1)
    entry_clock = datetime.combine(datetime.fromisoformat(window['entry_date']).date(), time(9, 30), tzinfo=LOCAL)
    assert stamp(first_commit) < entry_clock and stamp(signal['generated_at']) <= stamp(first_commit)
    risk = risk_vintage(observations, coverage['completed_at'])
    sources = {row['symbol']: row for row in read(spec['canonical_sources'])}
    assert len(sources) == coverage['stocks_verified']
    targets = {}
    for symbol in symbols:
        row = sources.get(symbol)
        bars = None
        if row:
            assert sha(row['bars']) == row['bars_sha256']
            bars = pd.read_parquet(path(row['bars']))
        states = {day: data.get(symbol, 'UNKNOWN_NOT_IN_RETURNED_LIST') for day, data in risk.items()}
        targets[symbol] = quote_target(signal, sessions, bars, coverage['completed_at'], 1, states)
    output = ROOT / spec['report_directory']
    output.mkdir(parents=True)
    write(output / 'targets.json', targets)
    metrics = quote_metrics(rankings, targets, 20)
    report = dict(status='PRE_ENTRY_FROZEN_SIGNAL_H1_LATE_QUOTE_RECONSTRUCTION', checked_at=utcnow(), window=window,
                  signal_path=signal_file, signal_first_commit_at=first_commit, signal_audit_sha256=sha(spec['signal_audit']),
                  source_observed_at=coverage['completed_at'], target_denominator=len(targets),
                  target_states=dict(Counter(r['status'] for r in targets.values())), four_model_metrics=metrics,
                  planning_protocol_sha256=sha(protocol), targets_sha256=sha(output / 'targets.json'),
                  independent_signal_cohorts=1, executed_orders=0, qualified_win_rate=None)
    assert audit['signal'] == signal_file
    write(output / 'evaluation.json', report)
    print(report)


if __name__ == '__main__':
    run(sys.argv[1])
