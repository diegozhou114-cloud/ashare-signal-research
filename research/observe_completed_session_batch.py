"""Evaluate the sealed, before-entry batch ranking through the shared observer."""
import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import write_json
from asr_forward_akshare_v80 import current_context, target_window
from asr_forward_v53 import current_session
from asr_four_model_forward_v86 import MODELS
from asr_quote_eval_v81 import calendar_extension
from asr_signal_audit_v87 import committed, path, read, require, sha
from research import observe_archived_top20 as observer


def load_signal(ranking_report):
    committed(ranking_report)
    report = read(ranking_report)
    require(report['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and report['source_qualified']
            and not report['unknown'] and set(report['rankings']) == set(MODELS), 'Incomplete batch ranking')
    require(report['verified_bars'] + len(report['excluded_whole_day_halts']) == report['universe_count']
            and report['candidates'] + sum(report['feature_exclusions'].values()) == report['verified_bars'],
            'Changed eligibility denominator')
    ranking_paths = {name: path(row['file']) for name, row in report['rankings'].items()}
    rankings = {}
    for name, file in ranking_paths.items():
        committed(file)
        require(sha(file) == report['rankings'][name]['sha256'], 'Changed ranking: ' + name)
        frame = pd.read_parquet(file)
        require(len(frame) == report['candidates'] and frame.date.eq(report['day']).all() and frame.symbol.is_unique,
                'Wrong ranking scope: ' + name)
        rankings[name] = frame
    symbols = sorted(rankings[MODELS[0]].symbol)
    require(all(set(frame.symbol) == set(symbols) for frame in rankings.values()), 'Mismatched model populations')
    require(sha(path(ranking_report).with_name('source_hashes.json')) == report['source_hashes_sha256'],
            'Changed ranking evidence inventory')
    signal = dict(signal_date=report['day'], generated_at=report['generated_at'],
                  benchmark_sessions=report['benchmark_sessions'])
    return signal, rankings, symbols


def prepare(contexts, ranking_report):
    now = datetime.now(timezone.utc)
    signal, rankings, _ = load_signal(ranking_report)
    for context in contexts:
        committed(context)
    day = read(contexts[-1])['day']
    current_session(day, now)
    _, benchmark, _ = current_context(dict(day=day, context_protocol=contexts[-1]))
    days = benchmark.date.tolist()
    calendar_extension(signal['benchmark_sessions'], days)
    windows = [target_window(signal['signal_date'], days, horizon) for horizon in (1, 3, 5)]
    require(any(window['exit_date'] == day for window in windows), 'The signal has no scheduled exit today')
    symbols = sorted(set().union(*(set(frame.symbol.head(20)) for frame in rankings.values())))
    signal_day = signal['signal_date']
    directory = f'asr_batch_observations/{signal_day}/{day}'
    inputs = [ranking_report, *contexts, 'research/observe_archived_top20.py',
              'research/observe_completed_session_batch.py', 'asr_batch_market_data.py']
    target = path(f'research/asr_daily_contracts/{day}/batch_observation_{signal_day}.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json(target, dict(day=day, registered_at=now.isoformat(), history_start='2025-01-01',
                            archived_profiles=[ranking_report], market_contexts=contexts, symbols=symbols,
                            data_directory='data_research/' + directory, report_directory='reports_v3/' + directory,
                            frozen_sha256={name: sha(name) for name in inputs}))
    return target


def observe(protocol, previous=None):
    committed(protocol)
    report, = read(protocol)['archived_profiles']
    resolved = load_signal(report)
    original_read = observer.read

    def read_profile(file):
        # The shared observer uses this path to verify the original commit was made before entry.
        return {'signal': report} if file == report else original_read(file)

    with (patch.object(observer, 'validated_audit', return_value=None),
          patch.object(observer, 'scope_for', return_value=nullcontext()),
          patch.object(observer, 'signal_inputs', return_value=resolved),
          patch.object(observer, 'read', side_effect=read_profile)):
        observer.observe(protocol, previous)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    prepare_args = commands.add_parser('prepare')
    prepare_args.add_argument('ranking_report')
    prepare_args.add_argument('contexts', nargs='+')
    run_args = commands.add_parser('observe')
    run_args.add_argument('protocol')
    run_args.add_argument('--previous')
    arguments = parser.parse_args()
    if arguments.action == 'prepare':
        print(prepare(arguments.contexts, arguments.ranking_report))
    else:
        observe(arguments.protocol, arguments.previous)
