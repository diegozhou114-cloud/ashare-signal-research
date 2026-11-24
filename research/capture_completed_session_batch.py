"""Register or collect the full audited after-close stock pool."""
import argparse
from datetime import datetime, timezone

from asr_batch_market_data import collect
from asr_eastmoney_pairs_v78 import write_json
from asr_forward_v53 import current_session
from asr_four_model_forward_v86 import REGISTRY, current_context, load_registry
from asr_signal_audit_v87 import committed, path, read, require, sha
from research.recover_public_capture_factors import assemble, recover, recoverable


def prepare(context_protocol):
    committed(context_protocol)
    context = read(context_protocol)
    day = context['day']
    now = datetime.now(timezone.utc)
    current_session(day, now)
    eligible, _, audit = current_context(dict(day=day, context_protocol=context_protocol))
    registry = load_registry()
    symbols = sorted(row['symbol'] for row in eligible)
    inputs = [context_protocol, audit['current_universe'],
              context['report_directory'] + '/context_audit.json',
              context['report_directory'] + '/summary.json', REGISTRY,
              'asr_batch_market_data.py', 'asr_open_market_data.py', 'asr_sina_factors_v79.py',
              'asr_forward_akshare_v80.py', 'research/capture_completed_session_batch.py',
              'research/recover_public_capture_factors.py']
    target = path(f'research/asr_daily_contracts/{day}/four_model_batch_raw.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    write_json(target, dict(day=day, registered_at=now.isoformat(), start='2025-01-01',
                            stocks=len(symbols), symbols=symbols, minimum_rows=1,
                            context_protocol=context_protocol, data_directory=f'data_research/asr_batch_current/{day}',
                            published_signal=False, models=registry['models'],
                            frozen_sha256={file: sha(file) for file in inputs}))
    return target


def run(protocol, previous=None, output=None):
    committed(protocol)
    spec = read(protocol)
    current_session(spec['day'], datetime.now(timezone.utc))
    for file, digest in spec['frozen_sha256'].items():
        require(sha(file) == digest, 'Changed capture input: ' + file)
    eligible, _, _ = current_context(spec)
    require(spec['symbols'] == sorted(row['symbol'] for row in eligible)
            and spec['stocks'] == len(eligible) and spec['minimum_rows'] == 1, 'Changed capture scope')
    require((previous is None) == (output is None), 'Provide previous and a new output together')
    output = path(output or spec['data_directory'])
    records = collect(spec['symbols'], spec['start'], spec['day'], output,
                      minimum_rows=spec['minimum_rows'], previous=path(previous) if previous else None)
    print(f'{sum(row["ok"] for row in records)} / {len(records)} canonical tables', flush=True)
    if previous is None and any(map(recoverable, records)):
        checkpoint = output.with_name(output.name + '_factors')
        combined = output.with_name(output.name + '_combined')
        recover(protocol, output, checkpoint, ())
        assemble(protocol, output, combined, (checkpoint,))
        return combined
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('prepare').add_argument('context_protocol')
    runner = commands.add_parser('run')
    runner.add_argument('protocol')
    runner.add_argument('--previous')
    runner.add_argument('--output')
    args = parser.parse_args()
    if args.action == 'prepare':
        print(prepare(args.context_protocol))
    else:
        print(run(args.protocol, args.previous, args.output))
