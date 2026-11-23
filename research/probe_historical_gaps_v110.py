"""Bounded dual-source pilot of the first three inherited raw-price gaps."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

from asr_akshare_router_live import run_provider

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = ('akshare_eastmoney', 'akshare_sina')


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def availability(bars, case):
    if (bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing
        or not bars.date.between(case['start'], case['end']).all()):
        raise ValueError('Invalid diagnostic historical dates')
    row = bars.loc[bars.date.eq(case['required_session'])]
    result = dict(required_session=case['required_session'], rows=len(bars),
        target_rows=len(row), source_bar_present=not row.empty,
        absence_proves_suspension=False, historical_pit_certified=False,
        previous_close_reference_certified=False, account_settlement_ready=False)
    if not row.empty:
        fields = ['raw_open', 'raw_high', 'raw_low', 'raw_close', 'volume', 'amount']
        values = row[fields].iloc[0].astype(float)
        if not np.isfinite(values).all() or (values.iloc[:4] <= 0).any() or (values.iloc[4:] < 0).any():
            raise ValueError('Invalid target raw values')
        result.update(target_raw_values=values.to_dict(), positive_volume=bool(values.volume > 0),
                      source_quote_only_not_replay_input=True)
    return result


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, digest in spec['frozen_sha256'].items():
        assert sha(p) == digest, p
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if directory.exists() or public.exists():
        raise FileExistsError('Never repeat or overwrite a historical gap pilot')
    queue = pd.read_csv(ROOT / spec['source_queue'])
    calendar = pd.read_csv(ROOT / spec['calendar']).date.tolist()
    selected = queue.drop_duplicates(['date', 'symbol']).head(3)
    assert list(zip(selected.date, selected.symbol)) == [(c['date'], c['symbol']) for c in spec['cases']]
    assert len(spec['cases']) == 3 and spec['maximum_http_requests'] == 21
    directory.mkdir(parents=True); public.mkdir(parents=True)
    results, unavailable = [], {}
    for case in spec['cases']:
        reason_rows = queue.loc[queue.date.eq(case['date']) & queue.symbol.eq(case['symbol'])]
        reasons = sorted(reason_rows.reason.tolist())
        expected = calendar[calendar.index(case['date']) - 1] if reasons == ['MISSING_PREVIOUS_SESSION'] else case['date']
        assert case['required_session'] == expected and case['reasons'] == reasons
        attempts, chosen = [], None
        for provider in PROVIDERS:
            if provider in unavailable:
                attempts.append(dict(provider=provider, skipped=True, reason=unavailable[provider])); continue
            result = run_provider(directory / case['symbol'] / provider, provider,
                                  case['symbol'], case['start'], case['end'])
            attempt = dict(provider=provider, worker=result)
            if result['ok']:
                assert sha(result['bars']) == result['bars_sha256']
                attempt['availability'] = availability(pd.read_parquet(result['bars']), case)
                if attempt['availability']['source_bar_present']:
                    chosen = provider
            elif result.get('category') == 'UNAVAILABLE':
                unavailable[provider] = result.get('error_type', 'UNAVAILABLE')
            attempts.append(attempt)
            if chosen:
                break
        results.append(dict(**case, selected_provider=chosen, attempts=attempts,
            historical_gap_resolved=False, absence_is_not_status_evidence=True))
        print(json.dumps(dict(symbol=case['symbol'], selected_provider=chosen), ensure_ascii=False), flush=True)
    requests = len(list(directory.rglob('http/*/request.json')))
    assert requests <= spec['maximum_http_requests']
    write(public / 'summary.json', dict(phase=spec['phase'], finished_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol), cases=results, actual_http_requests=requests,
        target_bar_candidates=sum(r['selected_provider'] is not None for r in results),
        unavailable_for_remainder_of_pilot=unavailable,
        evidence_sha256={str(p.relative_to(ROOT)):sha(str(p.relative_to(ROOT))) for p in directory.rglob('*') if p.is_file()},
        current_full_market_capture_untouched=True, independent_factor_backup_qualified=False,
        old_unknown_fields_unchanged=True, new_account_replays=0, new_model_fits=0,
        qualified_win_rate=None, model_promoted=False))
    print((public / 'summary.json').relative_to(ROOT))


if __name__ == '__main__':
    run(sys.argv[1])
