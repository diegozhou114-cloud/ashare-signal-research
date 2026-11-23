"""Observe fixed, pre-entry four-model rankings on new completed sessions."""
import argparse
from collections import Counter
from datetime import datetime, time, timezone
import subprocess

import pandas as pd

from asr_batch_market_data import collect
from asr_context_audit_v88 import reconstruct
from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_akshare_v80 import current_context
from asr_forward_v53 import LOCAL, current_session
from asr_four_model_forward_v86 import MODELS, quote_metrics, signal_inputs
from asr_four_model_gate_v147 import scope_for, validated_audit
from asr_quote_eval_v81 import calendar_extension, quote_target, risk_vintage, stamp, target_window
from asr_signal_audit_v87 import committed, path, read, sha
from run_cash_conservation_v139 import ROOT, write


def seal_context(protocol):
    spec = read(protocol)
    directory = path(spec['report_directory'])
    paths = [str((directory / name).relative_to(ROOT)) for name in
             ('summary.json', 'context_audit.json', 'current_universe.json')]
    tracked = [subprocess.run(['git', 'cat-file', '-e', 'HEAD:' + name], cwd=ROOT,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
               for name in paths]
    if all(tracked):
        return
    if any(tracked):
        raise ValueError('Incomplete completed-session context commit')
    _, _, universe, _, _, _, _ = reconstruct(protocol)
    audit = read(directory / 'context_audit.json')
    assert audit['status'] == 'PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING' and audit['day'] == spec['day']
    assert universe == read(directory / 'current_universe.json')
    assert sha(directory / 'summary.json') == audit['summary_sha256']
    assert sha(directory / 'current_universe.json') == audit['current_universe_sha256']
    subprocess.run(['git', 'add', '--', *paths], cwd=ROOT, check=True)
    subprocess.run(['git', 'commit', '--only', '-m', f'Seal the {spec["day"]} completed-session receipts',
                    '--', *paths], cwd=ROOT, check=True)


def observe(protocol, previous=None):
    committed(protocol)
    spec = read(protocol)
    for file, expected in spec['frozen_sha256'].items():
        assert sha(file) == expected, file
    day = spec['day']
    now = datetime.now(timezone.utc)
    current_session(day, now)
    assert stamp(spec['registered_at']) <= now
    contexts = []
    for name in spec['market_contexts']:
        date = read(name)['day']
        if date == day:
            seal_context(name)
        _, benchmark, audit = current_context({'day': date, 'context_protocol': name})
        contexts.append((name, {'day': date, 'observed_at': now.isoformat(),
                                'current_universe': audit['current_universe']}, None))
    dates = benchmark.date.tolist()
    assert dates[-1] == day
    models, union = [], set()
    for profile in spec['archived_profiles']:
        validated_audit(profile)
        with scope_for(profile):
            signal, rankings, symbols = signal_inputs(profile)
        calendar_extension(signal['benchmark_sessions'], dates)
        horizons = {h: target_window(signal['signal_date'], dates, h) for h in (1, 3, 5)}
        assert len(symbols) >= 20
        due = {h: window for h, window in horizons.items()
               if window['status'] == 'QUOTE_WINDOW_OBSERVED' and window['exit_date'] == day}
        if due:
            entry = next(iter(due.values()))['entry_date']
            opening = datetime.combine(datetime.fromisoformat(entry).date(), time(9, 30), tzinfo=LOCAL)
            committed_at = subprocess.check_output(
                ['git', 'log', '--diff-filter=A', '-1', '--format=%cI', '--', read(profile)['signal']],
                cwd=ROOT, text=True).strip()
            assert stamp(signal['generated_at']) <= stamp(committed_at) < opening
            selected = set().union(*(set(rankings[m].symbol.head(20)) for m in MODELS))
            union.update(selected)
            models.append((signal, rankings, symbols, selected, due))
    assert models and sorted(union) == spec['symbols']
    records = collect(sorted(union), spec['history_start'], day, ROOT / spec['data_directory'],
                      minimum_rows=1, previous=previous)
    assert len(records) == len(union) and {r['symbol'] for r in records} == union
    bars = {}
    for row in records:
        if row['ok']:
            assert sha(row['bars']) == row['bars_sha256']
            bars[row['symbol']] = pd.read_parquet(path(row['bars']))
    observed = utcnow()
    current_session(day, stamp(observed))
    risk = risk_vintage(contexts, observed)
    public = ROOT / spec['report_directory']
    public.mkdir(parents=True)
    reports = []
    for signal, rankings, symbols, selected, horizons in models:
        for h, window in horizons.items():
            targets = {}
            for symbol in symbols:
                if symbol not in selected:
                    targets[symbol] = dict(canonical_open_return=None, raw_open_return=None,
                                           status='OUTSIDE_FROZEN_TOP20_UNION')
                    continue
                states = {d: members.get(symbol, 'UNKNOWN_NOT_IN_RETURNED_LIST') for d, members in risk.items()}
                targets[symbol] = quote_target(signal, dates, bars.get(symbol), observed, h, states)
            target_file = public / f'{signal["signal_date"]}_h{h}_targets.json'
            write(target_file, targets)
            reports.append(dict(signal=signal['signal_date'], horizon=h, window=window, selected=len(selected),
                               full_candidate_denominator=len(symbols),
                               coverage=dict(Counter(t['status'] for t in targets.values())),
                               targets_sha256=sha(target_file), metrics=quote_metrics(rankings, targets, 20)))
    result = dict(status='PRE_ENTRY_FROZEN_TOP20_OBSERVATION', observed_at=observed, day=day,
                  protocol_sha256=sha(protocol), unique_required_symbols=len(union),
                  known_symbols=len(bars), raw_providers=dict(Counter(r['raw_provider'] for r in records if r['ok'])),
                  full_market_quote_collection=False, physically_settled=False, assessments=reports,
                  qualified_win_rate=None)
    write(public / 'evaluation.json', result)
    print(dict(day=day, observed_symbols=len(bars), expected=len(union),
               complete_pairs=sum(r['metrics']['paired_top_k_quotes_ready'] for r in reports)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('--previous')
    args = parser.parse_args()
    observe(args.protocol, args.previous)
