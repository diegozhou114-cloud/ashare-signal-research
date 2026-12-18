"""Resume a registered close capture from completed stock receipts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import chain

from asr_batch_market_data import collect, reusable_rows
from asr_eastmoney_pairs_v78 import write_json
from asr_forward_v53 import LOCAL, current_session
from asr_signal_audit_v87 import committed, path, read, require, sha
from research.run_public_close_session import seal_ranking


def run(day, previous, output, workers):
    current_session(day, datetime.now(LOCAL))
    contract_dir = f'research/asr_daily_contracts/{day}'
    protocol = f'{contract_dir}/four_model_batch_raw.json'
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        require(sha(file) == digest, 'Changed capture input: ' + file)
    symbols, start, minimum = spec['symbols'], spec['start'], spec['minimum_rows']
    output = path(output)
    known = {}
    for directory in previous:
        known.update(reusable_rows(path(directory), set(symbols), start, day, minimum))
    require(not any(path(directory) == output for directory in previous), 'Output must be a new directory')
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / 'reused_sources.json', list(known.values()))
    pending = [symbol for symbol in symbols if symbol not in known]
    print(f'Reusing {len(known)} stock receipts, fetching {len(pending)}', flush=True)

    def collect_group(job):
        index, group = job
        records = collect(group, start, day, output / f'group_{index}', minimum_rows=minimum)
        print(f'Group {index}: {sum(row["ok"] for row in records)} / {len(group)}', flush=True)
        return records

    groups = [pending[offset::workers] for offset in range(workers) if pending[offset::workers]]
    with ThreadPoolExecutor(max_workers=workers) as executor:
        fetched = list(chain.from_iterable(executor.map(collect_group, enumerate(groups))))
    records = {**known, **{row['symbol']: row for row in fetched}}
    require(set(records) == set(symbols), 'Wrong combined capture scope')
    records = [records[symbol] for symbol in symbols]
    completed = sum(row['ok'] for row in records)
    write_json(output / 'manifest.json', dict(start=start, end=day, requested=len(records), completed=completed,
                 source_complete=completed == len(records), reused=len(known), records=records, qualified_win_rate=None))
    print(f'{completed} / {len(records)} stock receipts ready for independent audit', flush=True)
    return output


def seal(day, output):
    contract_dir = f'research/asr_daily_contracts/{day}'
    protocol = f'{contract_dir}/four_model_batch_raw.json'
    halt_protocol = f'{contract_dir}/market_sse_halts.json'
    halt_report = read(halt_protocol)['report']
    evidence = dict(protocol=halt_protocol, report=halt_report) if path(halt_report).is_file() else None
    capture = path(output)
    seal_ranking(day, protocol, halt_protocol, evidence, capture, capture)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('day')
    parser.add_argument('output')
    parser.add_argument('--previous', action='append', default=[])
    parser.add_argument('--workers', type=int, choices=range(1, 7), default=4)
    parser.add_argument('--seal', action='store_true')
    args = parser.parse_args()
    if not (args.seal and (path(args.output) / 'manifest.json').is_file()):
        run(args.day, args.previous, args.output, args.workers)
    if args.seal:
        seal(args.day, args.output)
