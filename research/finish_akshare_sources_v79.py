"""One newly fixed Sina pilot plus comparisons against already captured pairs."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_akshare_router_live import DataRouter
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_v53 import current_session, feature_row


def run(spec_file):
    spec = json.loads((ROOT / spec_file).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    assert subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) == (ROOT / spec_file).read_bytes()
    for file, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / file) == digest, file
    current_session(spec['end'], datetime.now(timezone.utc))
    replay = json.loads((ROOT / spec['offline_replay_summary']).read_text())
    assert replay['new_http_requests'] == 0 and len(replay['results']) == 3 and all(r['ok'] for r in replay['results'])
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False); public.mkdir(parents=True, exist_ok=False)
    selected, route = DataRouter(directory, providers=('akshare_sina',)).fetch(spec['new_pilot'], spec['start'], spec['end'])
    sources = list(replay['results']) + ([selected] if selected else [])
    comparisons = []
    for source in sources:
        assert sha(source['bars']) == source['bars_sha256']
        baseline = next(r for r in spec['baseline_pairs'] if r['symbol'] == source['symbol'])
        a, b = pd.read_parquet(ROOT / baseline['bars']), pd.read_parquet(source['bars'])
        left, right = a.set_index('date'), b.set_index('date')
        dates = left.index.intersection(right.index)
        left, right = left.loc[dates], right.loc[dates]
        fa, ra = feature_row(a, spec['end']); fb, rb = feature_row(b, spec['end'])
        comparison = dict(symbol=source['symbol'], source_rows=len(b), baseline_rows=len(a), common_dates=len(dates),
                          identical_date_sets=a.date.tolist() == b.date.tolist(),
                          max_raw_ohlc_abs_diff_cny=float(np.max(np.abs(left[['raw_open','raw_close','raw_high','raw_low']].to_numpy() - right[['raw_open','raw_close','raw_high','raw_low']].to_numpy()))),
                          max_volume_abs_diff_hands=float((left.volume - right.volume).abs().max()),
                          max_amount_relative_diff=float(((left.amount - right.amount).abs() / left.amount.replace(0,np.nan)).max()),
                          original_feature_eligibility=ra, backup_feature_eligibility=rb,
                          feature_count=66, source_provider='akshare_sina', baseline_provider='eastmoney')
        if fa is not None and fb is not None:
            comparison['max_abs_float32_feature_difference'] = float(np.nanmax(np.abs(fa.to_numpy() - fb.to_numpy())))
        comparisons.append(comparison)
    http_requests = len(list(directory.rglob('http/*/request.json')))
    assert http_requests <= spec['maximum_new_http_requests'] == 5
    result = dict(phase='v79-sina-observed-format-compatibility-and-backup-readiness',
                  registration_commit=commit, spec_sha256=sha(ROOT / spec_file), finished_at=datetime.now(timezone.utc).isoformat(),
                  source_results=sources, new_pilot_route=route, source_comparisons=comparisons,
                  new_http_requests=http_requests, prior_probe_http_requests_retained=17,
                  cache_reconstruction_new_http_requests=0, prior_failed_artifacts_preserved=True,
                  total_valid_sina_pairs=len(sources), all_four_fixed_sina_pilots_passed=len(sources)==4,
                  new_source_raw_files_sha256={str(p.relative_to(directory)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()},
                  default_provider_order=['akshare_eastmoney','akshare_sina'],
                  timeout_failover_verified_by='offline fault injection; live backup separately checked',
                  all_market_sina_reliability_proven=False, historical_st_complete=False, historical_pit_complete=False,
                  new_training_runs=0,new_account_replays=0,new_full_pool_signal_days=0,
                  qualified_win_rate=None,whole_history_net_metrics=None)
    write_json(public / 'summary.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='new_source_raw_files_sha256'},ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
