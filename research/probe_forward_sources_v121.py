"""Bounded live source check of the session-aware client; never a new signal."""
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_collect_v120 import collect_originals
from asr_market_data_v111 import ASRDataClient
from research.probe_akshare_live_v93 import check_bars, compare


def read(path):
    return json.loads(Path(path).read_text())


def run(protocol):
    spec = read(ROOT / protocol)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + protocol], cwd=ROOT) != (ROOT / protocol).read_bytes():
        raise ValueError('Commit the source plan before live requests')
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Changed input: ' + name)
    if {name: version(name) for name in spec['versions']} != spec['versions']:
        raise ValueError('Changed runtime')
    now = datetime.now(timezone.utc)
    if (datetime.fromisoformat(spec['registered_at']) > now
        or spec['end'] >= now.astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
        or spec['start'] != '2025-01-01'
        or spec['symbols'] != ['sh600000', 'sz000001'] or spec['maximum_new_http_requests'] != 19):
        raise ValueError('Invalid completed-session probe or request ceiling')
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if directory.exists() or public.exists():
        raise FileExistsError('Keep prior attempts; output directories must be new')
    directory.mkdir(parents=True); public.mkdir(parents=True)
    write_json(directory / 'started.json', dict(registration_commit=commit, protocol_sha256=sha(ROOT / protocol)))
    results, processes, comparison = [], [], None
    begin, original_popen, execution_error = time.monotonic(), subprocess.Popen, None

    def popen(*args, **kwargs):
        child = original_popen(*args, **kwargs)
        processes.append(child)
        return child

    def inspect_result(result, route):
        row = dict(result=result, route=route, qualified_source_bars=False)
        if result['ok']:
            try:
                row['bar_checks'] = check_bars(pd.read_parquet(result['bars']), spec['start'], spec['end'])
                row['qualified_source_bars'] = True
            except (ValueError, AssertionError) as error:
                row['validation_error'] = str(error)
        results.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return row

    reason = 'DEFAULT_PRIMARY_NOT_QUALIFIED_OR_BACKUP_ALREADY_ATTEMPTED'
    try:
        with patch.object(subprocess, 'Popen', side_effect=popen):
            # Exercise the exact collector imported by the new forward adapter.
            # It requires the end session and retains short listings as evidence.
            records, _ = collect_originals(spec['symbols'], {}, directory / 'default', spec['end'], 14)
            for record in records:
                route_file = directory / 'default/live/vendor' / record['symbol'] / 'route.json'
                inspect_result(record, read(route_file) if route_file.exists() else None)
            first = results[0]
            if all(r['qualified_source_bars'] and r['result']['raw_provider'] == 'akshare_eastmoney'
                and r['route'] is not None and len(r['route']['attempts']) == 1 for r in results):
                reason = 'CONTROLLED_PRIMARY_SKIP_FOR_LIVE_BACKUP_CHECK_NOT_REAL_TIMEOUT'
                client = ASRDataClient(directory / 'backup', required_sessions=[spec['end']], minimum_rows=1)
                client.router.unavailable['akshare_eastmoney'] = reason
                result = client.fetch(spec['symbols'][0], spec['start'], spec['end'])
                backup = inspect_result(result, read(client.directory / 'vendor' / spec['symbols'][0] / 'route.json'))
                if backup['qualified_source_bars']:
                    comparison = compare(pd.read_parquet(first['result']['bars']), pd.read_parquet(result['bars']), spec['end'])
    except Exception as error:
        execution_error = dict(type=type(error).__name__, error=str(error))
        raise
    finally:
        children = []
        for child in processes:
            cleanup = child.poll() is None
            if cleanup:
                child.kill(); child.wait(timeout=1)
            children.append(dict(pid=child.pid, returncode=child.poll(), cleanup_needed=cleanup))
        requests = sorted(directory.rglob('http/*/request.json'))
        receipts = [dict(request=str(p.relative_to(ROOT)), receipt=read(p.with_name('receipt.json'))
                         if p.with_name('receipt.json').exists() else None) for p in requests]
        assert len(requests) <= spec['maximum_new_http_requests']
        assert all(child['returncode'] is not None for child in children)
        for row in receipts:
            receipt = row['receipt']
            if receipt is not None:
                assert receipt['retries'] == receipt['redirects_followed'] == 0
                if 'response_sha256' in receipt:
                    assert sha(ROOT / Path(row['request']).with_name('response.bin')) == receipt['response_sha256']
        summary = dict(phase='v121-session-aware-live-source-diagnostic', registration_commit=commit,
            protocol_sha256=sha(ROOT / protocol), finished_at=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=time.monotonic() - begin, data_asof=spec['end'], results=results,
            actual_new_http_requests=len(requests), maximum_new_http_requests=19, http_receipts=receipts,
            children=children, all_children_reaped=True, controlled_backup_reason=reason, comparison=comparison,
            live_raw_providers_validated=sorted({r['result']['raw_provider'] for r in results if r['qualified_source_bars']}),
            default_pilot_complete=len(results) >= 2 and all(r['qualified_source_bars'] for r in results[:2]),
            execution_error=execution_error, factor_cache_used=False, independent_live_factor_fallback_qualified=False,
            new_forward_signals=0, new_training_runs=0, new_account_replays=0, new_unseen_return_samples=0,
            historical_pit_certified=False, qualified_win_rate=None, model_promoted=False,
            evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
        write_json(public / 'summary.json', summary)
        print(json.dumps({k:v for k,v in summary.items() if k not in ('results', 'http_receipts', 'evidence_sha256')}, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
