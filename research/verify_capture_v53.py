"""Independently reconcile the failed full-pool attempt and source-only probes."""
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v53'
DAY = '2026-11-13'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(name):
    return json.loads((ROOT/name).read_text())


def run():
    base = f'reports_v3/asr_v53/forward/{DAY}'
    capture = read(base+'/capture.json')
    spec = read('research/asr_v53_forward_capture.json')
    commit = capture['registration_commit']
    committed_at = subprocess.check_output(['git', 'show', '-s', '--format=%cI', commit], cwd=ROOT).decode().strip()
    assert datetime.fromisoformat(committed_at) < datetime.fromisoformat(capture['started_at'])
    for name in ['research/asr_v53_forward_capture.json']+list(spec['frozen_sha256']):
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT), name
    for name, digest in spec['frozen_sha256'].items(): assert sha(ROOT/name) == digest, name
    for name, digest in capture['evidence_sha256'].items(): assert sha(ROOT/name) == digest, name
    universe = read(base+'/universe.json')
    rows = read(base+'/outcomes.json')
    requested = {r['symbol'] for r in universe if r['reason'] is None}
    assert len(requested) == len(rows) == len({r['symbol'] for r in rows}) == 3052
    assert requested == {r['symbol'] for r in rows}
    journal = [json.loads(line) for line in (ROOT/f'data_research/asr_v53/forward/{DAY}/outcomes.jsonl').read_text().splitlines()]
    assert sorted(journal, key=lambda r: r['symbol']) == rows
    assert capture['source_success'] == sum(r['ok'] for r in rows) == 18
    assert capture['source_failed'] == sum(not r['ok'] for r in rows) == 3034
    assert capture['feature_eligible'] == sum(r['eligible'] for r in rows) == 16
    assert not capture['capture_complete'] and capture['failure'].startswith('ValueError: Incomplete source collection')
    assert capture['qualified_win_rate'] is None and capture['whole_history_net_metrics'] is None
    assert not capture['new_market_replay'] and not capture['future_returns_observed'] and not capture['model_retrained']
    assert not list((ROOT/base).glob('*ranking*')) and not list((ROOT/base).glob('*top20*'))
    assert not (ROOT/f'data_research/asr_v53/forward/{DAY}/features.parquet').exists()
    http = []
    for path in (ROOT/f'data_research/asr_v53/forward/{DAY}/http').rglob('receipts.json'):
        receipts = json.loads(path.read_text())
        assert len(receipts) == 1
        for receipt in receipts:
            http.append(receipt)
            assert datetime.fromisoformat(receipt['started_at']) >= datetime.fromisoformat(capture['started_at'])
            if 'file' in receipt: assert sha(ROOT/receipt['file']) == receipt['sha256']
            else: assert receipt['error']
    for row in rows:
        if row['ok']:
            b = pd.read_parquet(ROOT/row['bars_file'])
            source = ROOT/f"data_research/asr_v53/forward/{DAY}/http/{row['symbol']}/attempt{row['attempt']}"
            parsed = {}
            for mode in ['raw', 'hfq']:
                receipt = json.loads((source/mode/'receipts.json').read_text())[0]
                raw = json.loads((ROOT/receipt['file']).read_bytes())['data']
                assert raw['code'] == row['symbol'][2:]
                parsed[mode] = [line.split(',') for line in raw['klines']]
                assert [line[0] for line in parsed[mode]] == b.date.tolist()
                for index, col in enumerate(['open', 'close', 'high', 'low'], 1):
                    np.testing.assert_array_equal(b[('raw_' if mode == 'raw' else '')+col], [float(line[index]) for line in parsed[mode]])
            np.testing.assert_array_equal(b.volume, [float(line[5]) for line in parsed['raw']])
            np.testing.assert_array_equal(b.amount, [float(line[6]) for line in parsed['raw']])
            expected = len(b) >= 251 and b.date.iloc[-1] == DAY and b.volume.iloc[-1] > 0 and b.amount.tail(20).mean() >= 30000000
            assert row['eligible'] == expected
    repair = read('reports_v3/asr_v53/request_repair_probe.json')
    exact = read('reports_v3/asr_v53/exact_request_probe.json')
    alternative = read('reports_v3/asr_v53/alternative_amount_probe.json')
    assert repair['attempted'] == 8 and repair['parsed'] == 4
    assert exact['attempted'] == 4 and exact['parsed'] == 0
    assert alternative['attempted'] == alternative['parsed'] == 2
    for probe in [repair, exact, alternative]:
        assert not probe['rankings_generated'] and probe['qualified_win_rate'] is None
        for row in probe['records']:
            if 'file' in row: assert sha(ROOT/row['file']) == row['sha256']
    for row in repair['records']:
        if row['ok']:
            source = read(row['file'])['data'][row['name'].split('_')[0]]
            bars = source[row['data_key']]
            # Some dates append an action dictionary; that is not turnover amount.
            assert all(len(bar) == 6 or (len(bar) == 7 and isinstance(bar[6], dict)) for bar in bars)
    for row in alternative['records']:
        source = read(row['file'])
        assert source['fields'] == ['date', 'code', 'open', 'high', 'low', 'close', 'volume', 'amount', 'tradestatus', 'isST']
        assert row['last_date'] == source['rows'][-1][0] == '2026-11-12' < DAY
        assert all(float(bar[7]) >= 0 for bar in source['rows'])
    preserved = read('reports_v3/asr_v53/preservation_verification.json')
    for name, digest in preserved['checked_sha256'].items(): assert sha(ROOT/name) == digest, name
    result = dict(status='PASS_BLOCKED_CAPTURE_RECONCILED', signal_date=DAY, registration_commit=commit,
        requested=len(requested), source_success=18, source_failed=3034, feature_eligible_not_ranked=16,
        capture_complete=False, rankings_generated=False, http_requests=len(http),
        http_with_response=sum('file' in r for r in http), http_transport_errors=sum('error' in r for r in http),
        evidence_files_checked=len(capture['evidence_sha256']), bars_independently_reconciled=18,
        reason_counts=dict(Counter(r['reason'] or 'FEATURE_ELIGIBLE_NOT_RANKED' for r in rows)),
        old_files_preserved=preserved['checked_file_count'], alternative_provider_latest='2026-11-12',
        new_market_replay=False, qualified_win_rate=None,
        capture_sha256=sha(ROOT/base/'capture.json'), verifier_sha256=sha(Path(__file__)))
    with (PUB/'capture_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__': run()
