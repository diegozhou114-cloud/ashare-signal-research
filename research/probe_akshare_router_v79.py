"""Date-bound, separately registered SDK source capability check, not a signal."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_akshare_router_v79 import DataRouter, DEADLINES, LIMITS
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_v53 import current_session


def run(spec_file):
    spec = json.loads((ROOT / spec_file).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    assert subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) == (ROOT / spec_file).read_bytes()
    for file, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / file) == digest, file
    current_session(spec['end'], datetime.now(timezone.utc))
    assert spec['provider_deadlines_seconds'] == DEADLINES and spec['per_provider_http_limits'] == LIMITS
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    records, comparison = [], []
    for provider, symbols in spec['probe_symbols'].items():
        router = DataRouter(directory / provider, providers=(provider,))
        for symbol in symbols:
            selected, receipt = router.fetch(symbol, spec['start'], spec['end'])
            record = dict(provider=provider, symbol=symbol, **{k: v for k, v in receipt.items() if k != 'symbol'})
            if selected:
                record.update(bars=selected['bars'], bars_sha256=selected['bars_sha256'], rows=selected['rows'],
                              first=selected['first'], last=selected['last'])
                baseline_record = next(r for r in spec['baseline_pairs'] if r['symbol'] == symbol)
                base = pd.read_parquet(ROOT / baseline_record['bars']).set_index('date')
                actual = pd.read_parquet(selected['bars']).set_index('date')
                common = base.index.intersection(actual.index)
                if len(common):
                    left, right = base.loc[common], actual.loc[common]
                    comparison.append(dict(provider=provider, symbol=symbol, baseline_rows=len(base),
                        source_rows=len(actual), common_dates=len(common), identical_date_sets=base.index.equals(actual.index),
                        max_raw_ohlc_abs_diff_cny=float(np.max(np.abs(left[['raw_open', 'raw_close', 'raw_high', 'raw_low']].to_numpy() - right[['raw_open', 'raw_close', 'raw_high', 'raw_low']].to_numpy()))),
                        max_volume_abs_diff_hands=float((left.volume - right.volume).abs().max()),
                        max_amount_relative_diff=float(((left.amount - right.amount).abs() / left.amount.replace(0, np.nan)).max())))
            records.append(record)
            print(json.dumps(record, ensure_ascii=False), flush=True)
    receipts = {str(p.relative_to(directory)): sha(p) for p in sorted(directory.rglob('*')) if p.is_file()}
    http_attempts = len(list(directory.rglob('http/*/request.json')))
    assert http_attempts <= spec['maximum_http_requests']
    summary = dict(phase='v79-akshare-independent-provider-capability',
                   registration_commit=commit, spec_sha256=sha(ROOT / spec_file),
                   finished_at=datetime.now(timezone.utc).isoformat(), records=records,
                   source_comparisons=comparison, http_attempts=http_attempts,
                   receipts_sha256=receipts, hard_deadlines_seconds=DEADLINES,
                   offline_fault_injection_tests=10, live_timeout_injected=False,
                   new_training_runs=0, new_account_replays=0, new_full_pool_signal_days=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    write_json(public / 'summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'receipts_sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
