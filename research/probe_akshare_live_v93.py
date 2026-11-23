"""Small live availability check through the unchanged ASR data entry point.

Uses a completed session, fresh live factors and write-once evidence. This is
source validation, never a signal, historical PIT certificate or model backtest.
"""
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json
from asr_forward_v53 import feature_row
from asr_market_data import ASRDataClient


def read(path):
    return json.loads(Path(path).read_text())


def check_bars(bars, start, end):
    if (bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing
            or not bars.date.between(start, end).all() or bars.date.iloc[-1] != end
            or len(bars) < 251):
        raise ValueError('Missing, stale, duplicate or out-of-range daily bars')
    prices = ['raw_' + c for c in ('open', 'close', 'high', 'low')]
    if not np.isfinite(bars[prices + ['adjust_factor', 'volume', 'amount']]).all().all():
        raise ValueError('Nonfinite source values')
    if (bars[prices + ['adjust_factor']] <= 0).any().any() or (bars[['volume', 'amount']] < 0).any().any():
        raise ValueError('Invalid price, factor or volume/amount sign')
    if (bars.raw_high < bars[prices].max(axis=1)).any() or (bars.raw_low > bars[prices].min(axis=1)).any():
        raise ValueError('Invalid raw OHLC envelope')
    shares = bars.volume * 100
    traded = shares.gt(0)
    valid_amount = bars.amount.between(bars.raw_low * (shares - 100).clip(lower=0) * .99,
                                     bars.raw_high * (shares + 100) * 1.01) & bars.amount.gt(0)
    if not valid_amount.where(traded, bars.amount.eq(0)).all():
        raise ValueError('Volume/amount units or price envelope disagree')
    for c in ('open', 'close', 'high', 'low'):
        np.testing.assert_array_equal(bars[c], bars['raw_' + c] * bars.adjust_factor)
    return dict(rows=len(bars), first=bars.date.iloc[0], last=bars.date.iloc[-1],
                last_completed_session_present=True, training_price_formula_exact=True)


def compare(left, right, end):
    same_dates = left.date.tolist() == right.date.tolist()
    if not same_dates:
        return dict(passed=False, reason='SOURCE_DATES_DIFFER', same_dates=False)
    raw = ['raw_' + c for c in ('open', 'close', 'high', 'low')]
    adjusted = ['open', 'close', 'high', 'low', 'adjust_factor']
    raw_equal = bool(np.array_equal(left[raw], right[raw]))
    adjusted_equal = bool(np.array_equal(left[adjusted], right[adjusted]))
    a, ar = feature_row(left, end)
    b, br = feature_row(right, end)
    features = None
    if ar is None and br is None:
        x, y = a.to_numpy(), b.to_numpy()
        missing_equal = bool(np.array_equal(np.isnan(x), np.isnan(y)))
        finite = np.isfinite(x) & np.isfinite(y)
        features = dict(columns=len(a.columns), same_column_order=list(a.columns) == list(b.columns),
                        same_nan_pattern=missing_equal,
                        max_abs_finite_difference=float(np.max(np.abs(x[finite] - y[finite]))) if finite.any() else None)
    return dict(passed=raw_equal and adjusted_equal, same_dates=True, rows=len(left),
                raw_OHLC_exact=raw_equal, canonical_OHLC_and_factors_exact=adjusted_equal,
                max_volume_difference_hands=float((left.volume - right.volume).abs().max()),
                max_amount_relative_difference=float(((left.amount - right.amount).abs() / left.amount.clip(lower=1)).max()),
                feature_exclusion_reasons=[ar, br], features=features)


def run(protocol):
    spec = read(ROOT / protocol)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + protocol], cwd=ROOT) != (ROOT / protocol).read_bytes():
        raise ValueError('Commit the live source plan before acquisition')
    for path, digest in spec['frozen_sha256'].items():
        if sha(ROOT / path) != digest:
            raise ValueError('Changed frozen input: ' + path)
    if {n: version(n) for n in spec['versions']} != spec['versions']:
        raise ValueError('Changed runtime versions')
    now = datetime.now(timezone.utc)
    if datetime.fromisoformat(spec['registered_at']) > now or spec['end'] >= now.astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat():
        raise ValueError('Only an already completed session is permitted')
    if (spec['symbols'], spec['start'], spec['end'], spec['maximum_new_http_requests']) != (
            ['sh600000', 'sz000001'], '2025-01-01', '2026-11-17', 19):
        raise ValueError('Changed fixed pilot or request budget')
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if directory.exists() or public.exists():
        raise FileExistsError('Keep all prior attempts; both output directories must be new')
    directory.mkdir(parents=True); public.mkdir(parents=True)
    write_json(directory / 'started.json', dict(registration_commit=commit, started_at=utcnow(), spec_sha256=sha(ROOT / protocol)))
    started, processes, results, execution_error = time.monotonic(), [], [], None
    original_popen = subprocess.Popen

    def observe_popen(command, **kwargs):
        process = original_popen(command, **kwargs)
        processes.append((process, command, time.monotonic()))
        return process

    def fetch(client, symbol, mode):
        begin = time.monotonic()
        result = client.fetch(symbol, spec['start'], spec['end'])
        row = dict(mode=mode, elapsed_seconds=time.monotonic() - begin, result=result,
                   route=read(client.directory / 'vendor' / symbol / 'route.json'))
        row['qualified_source_bars'] = False
        if result['ok']:
            try:
                row['bar_checks'] = check_bars(pd.read_parquet(result['bars']), spec['start'], spec['end'])
                row['qualified_source_bars'] = True
            except (ValueError, AssertionError) as error:
                row['bar_check_error'] = str(error)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    controlled_reason, comparison = 'FIRST_DEFAULT_OR_SINA_HEALTH_GATE_NOT_MET', None
    try:
        with patch.object(subprocess, 'Popen', side_effect=observe_popen):
            client = ASRDataClient(directory / 'default')  # No factor cache: test actual live factors.
            for symbol in spec['symbols']:
                fetch(client, symbol, 'LIVE_DEFAULT_NO_FAULT_INJECTION')
            first = results[0]
            if (first['qualified_source_bars'] and first['result']['raw_provider'] == 'akshare_eastmoney'
                    and 'akshare_sina' not in client.router.unavailable):
                controlled_reason = 'PRIMARY_EXPLICITLY_SKIPPED_TO_CHECK_LIVE_BACKUP_NOT_REAL_OUTAGE'
                backup = ASRDataClient(directory / 'controlled_backup')
                backup.router.unavailable['akshare_eastmoney'] = controlled_reason
                second = fetch(backup, spec['symbols'][0], 'LIVE_BACKUP_CONTROLLED_PRIMARY_SKIP')
                if second['qualified_source_bars']:
                    comparison = compare(pd.read_parquet(first['result']['bars']),
                                         pd.read_parquet(second['result']['bars']), spec['end'])
    except Exception as error:
        execution_error = dict(type=type(error).__name__, error=str(error))
        raise
    finally:
        children = []
        for process, command, dispatched in processes:
            cleanup = process.poll() is None
            if cleanup:
                process.kill(); process.wait(timeout=1)
            children.append(dict(pid=process.pid, command=command, returncode=process.poll(),
                                 parent_cleanup_needed=cleanup, elapsed_until_final_check=time.monotonic()-dispatched))
        requests = sorted(directory.rglob('http/*/request.json'))
        receipts = [dict(request=str(p.relative_to(ROOT)), receipt=read(p.with_name('receipt.json'))
                         if p.with_name('receipt.json').exists() else None) for p in requests]
        assert len(requests) <= spec['maximum_new_http_requests']
        assert all(c['returncode'] is not None for c in children)
        for entry in receipts:
            receipt = entry['receipt']
            if receipt is not None:
                assert receipt['retries'] == receipt['redirects_followed'] == 0
                if 'response_sha256' in receipt:
                    assert sha(ROOT / Path(entry['request']).with_name('response.bin')) == receipt['response_sha256']
        summary = dict(phase='v93-live-akshare-multi-source-check', registration_commit=commit,
                       spec_sha256=sha(ROOT/protocol), finished_at=utcnow(), elapsed_seconds=time.monotonic()-started,
                       results=results, controlled_backup_reason=controlled_reason, comparison=comparison,
                       actual_new_http_requests=len(requests), maximum_new_http_requests=19,
                       http_receipts=receipts, children=children, all_children_reaped=True,
                       default_pilot_complete=len(results)>=2 and all(r['qualified_source_bars'] for r in results[:2]),
                       live_raw_providers_validated=sorted({r['result']['raw_provider'] for r in results if r['qualified_source_bars']}),
                       execution_error=execution_error, data_asof=spec['end'], factor_cache_used=False,
                       independent_factor_live_fallback_qualified=False, historical_ST_complete=False,
                       historical_PIT_complete=False, new_current_context_days=0, new_signal_days=0,
                       new_training_runs=0, new_account_replays=0, new_performance_samples=0,
                       qualified_win_rate=None, model_promoted=False,
                       evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
        write_json(public / 'summary.json', summary)
        print(json.dumps({k:v for k,v in summary.items() if k not in ('results','evidence_sha256','http_receipts','children')}, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
