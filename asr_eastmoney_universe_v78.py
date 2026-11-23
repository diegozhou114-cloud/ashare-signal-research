"""Extend audited v78 pairs to the exact frozen3052 universe, with cache reuse.

This remains a current source/feature diagnostic, not PIT-qualified research or
a full-pool signal accepted by the older forward-evaluation streams.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time

import pandas as pd

from asr_eastmoney_pairs_v78 import AccessRestricted, Collector, ROOT, sha, utcnow, validate_pair, write_json
from asr_forward_v53 import current_session, feature_row, name_reason, score_same_input


def run(spec_file):
    spec_path = ROOT / spec_file
    spec = json.loads(spec_path.read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) != spec_path.read_bytes():
        raise ValueError('Commit full-universe protocol before collection')
    for file, digest in spec['frozen_sha256'].items():
        if sha(ROOT / file) != digest:
            raise ValueError('Changed registered file: ' + file)
    current_session(spec['end'], datetime.now(timezone.utc))
    universe = sorted((r for r in json.loads((ROOT / spec['universe']).read_text()) if r['reason'] is None), key=lambda r: r['symbol'])
    if len(universe) != 3052 or len({r['symbol'] for r in universe}) != 3052:
        raise ValueError('Wrong fixed universe')
    pilot = json.loads((ROOT / spec['cache_summary']).read_text())
    audit = json.loads((ROOT / spec['cache_audit']).read_text())
    if audit['status'] != 'PASS_SOURCE_RECEIPTS_AND_DIAGNOSTIC_PARITY' or not pilot['sample_complete']:
        raise ValueError('Audited paired pilot gate required')
    if audit['summary_sha256'] != sha(ROOT / spec['cache_summary']):
        raise ValueError('Changed cached summary')
    cache = {r['symbol']: r for r in pilot['records']}
    if len(cache) != 64 or spec['maximum_requests'] != 2 * (len(universe) - len(cache)):
        raise ValueError('Wrong cache or additional request budget')
    cache_directory = ROOT / spec['cache_directory']
    for file, digest in pilot['raw_receipts_sha256'].items():
        if sha(cache_directory / file) != digest:
            raise ValueError('Changed cached raw source: ' + file)
    for record in cache.values():
        if sha(ROOT / record['bars']) != record['bars_sha256']:
            raise ValueError('Changed cached bars')
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    started, started_at = time.monotonic(), utcnow()
    write_json(directory / 'registration.json', dict(commit=commit, spec_sha256=sha(spec_path), started_at=started_at))
    collector = Collector(directory / 'http', spec['maximum_requests'], spec['minimum_gap_seconds'])
    records, parts, failures, halt, execution_error, scores = [], [], 0, None, None, {}
    try:
        for row in universe:
            symbol = row['symbol']
            record = dict(symbol=symbol, frozen_name=row['name'], ok=False, cached=symbol in cache)
            try:
                if symbol in cache:
                    prior = cache[symbol]
                    bars = pd.read_parquet(ROOT / prior['bars'])
                    record.update(prior, cached=True)
                else:
                    raw = collector.fetch(symbol, 0, spec['start'], spec['end'])
                    hfq = collector.fetch(symbol, 2, spec['start'], spec['end'])
                    bars, facts = validate_pair(raw, hfq, symbol, spec['start'], spec['end'])
                    path = directory / (symbol + '.parquet')
                    bars.to_parquet(path, index=False, compression='zstd')
                    record.update(facts, ok=True, bars=str(path.relative_to(ROOT)), bars_sha256=sha(path))
                values, reason = feature_row(bars, spec['end'])
                record['feature_exclusion_reason'] = name_reason(record['provider_name']) or reason
                if record['feature_exclusion_reason'] is None:
                    values['date'], values['symbol'] = spec['end'], symbol
                    values['turnover20'] = float(bars.amount.tail(20).mean())
                    parts.append(values)
                if not record['cached']:
                    failures = 0
            except Exception as error:
                record.update(ok=False, error_type=type(error).__name__, error=str(error)[:1000])
                if isinstance(error, AccessRestricted):
                    halt = 'ACCESS_RESTRICTION_STOP'
                elif record['cached']:
                    halt = 'CACHE_INTEGRITY_OR_FEATURE_ERROR'
                else:
                    failures += 1
                    if failures >= spec['consecutive_failure_stop']:
                        halt = 'THREE_CONSECUTIVE_FAILURES'
            records.append(record)
            write_json(directory / (symbol + '.json'), record)
            if len(records) % 25 == 0 or not record['ok']:
                print(json.dumps(dict(completed=len(records), valid_pairs=sum(r['ok'] for r in records),
                                     requests=collector.count, last_symbol=symbol, error=record.get('error')), ensure_ascii=False), flush=True)
            if halt:
                break
        if len(records) == 3052 and all(r['ok'] for r in records) and parts:
            current_session(spec['end'], datetime.now(timezone.utc))
            import joblib
            bundles = {name: joblib.load(ROOT / file) for name, file in spec['models'].items()}
            if any(b['features'] != bundles['asr']['features'] for b in bundles.values()):
                raise ValueError('Different feature columns across frozen models')
            panel = pd.concat(parts, ignore_index=True).sort_values('symbol').reset_index(drop=True)
            panel.to_parquet(directory / 'features.parquet', index=False)
            for name, ranking in score_same_input(panel, bundles).items():
                path = public / (name + '__diagnostic_ranking.csv')
                ranking.to_csv(path, index=False)
                scores[name] = dict(rows=len(ranking), file=str(path.relative_to(ROOT)), sha256=sha(path))
    except Exception as error:
        execution_error = dict(error_type=type(error).__name__, error=str(error)[:1000])
        raise
    finally:
        collector.session.close()
        raw_hashes = {str(p.relative_to(directory)): sha(p) for p in sorted((directory / 'http').rglob('*')) if p.is_file()}
        summary = dict(phase='v78-fixed-universe-eastmoney-current-source-diagnostic',
                       registration_commit=commit, spec_sha256=sha(spec_path),
                       started_at=started_at, finished_at=utcnow(), elapsed_seconds=time.monotonic() - started,
                       requested_symbols=3052, attempted_symbols=len(records), valid_pairs=sum(r['ok'] for r in records),
                       cached_pairs=sum(r['ok'] and r['cached'] for r in records), http_requests=collector.count,
                       current_end_date_pairs=sum(r['ok'] and r['has_end_date'] for r in records),
                       unattempted_symbols=[r['symbol'] for r in universe[len(records):]],
                       source_complete=len(records) == 3052 and all(r['ok'] for r in records),
                       halted_reason=halt, execution_error=execution_error,
                       diagnostic_feature_rows=len(parts), records=records, raw_receipts_sha256=raw_hashes,
                       diagnostic_scores=scores, new_full_pool_signal_days=0,
                       current_complete_exchange_eligibility_certified=False,
                       provider_historical_st_available=False, historical_pit_complete=False,
                       source_calendar_completeness_certified=False,
                       new_training_runs=0, new_account_replays=0, parameter_search=False,
                       qualified_win_rate=None, whole_history_net_metrics=None)
        if (directory / 'features.parquet').exists():
            summary['features_sha256'] = sha(directory / 'features.parquet')
        write_json(public / 'summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k not in ('records', 'raw_receipts_sha256', 'unattempted_symbols')}, ensure_ascii=False))
    return summary


if __name__ == '__main__':
    run(sys.argv[1])
