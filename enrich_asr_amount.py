"""Validate preserved AKShare receipts without mutating the frozen bar snapshot."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from run_research_iteration import digest, write_json

ROOT = Path(__file__).resolve().parent


def validated_amount(bars, normalized_raw):
    raw = pd.DataFrame(normalized_raw)
    raw['date'] = pd.to_datetime(raw.day).dt.normalize()
    if raw.date.duplicated().any() or bars.date.duplicated().any():
        raise ValueError('Duplicate source/bar date')
    x = bars[['date']].merge(raw, on='date', how='left', validate='one_to_one', indicator=True)
    if not x['_merge'].eq('both').all() or len(x) != len(bars):
        raise ValueError('Unmatched preserved receipt')
    for field in ['open', 'high', 'low', 'close']:
        if not np.allclose(x[field], bars['raw_'+field], rtol=1e-8, atol=.011):
            raise ValueError('Raw price mismatch: '+field)
    if not np.allclose(x.volume, bars.volume_shares, rtol=1e-8, atol=.01):
        raise ValueError('Raw share volume mismatch')
    a = pd.to_numeric(x.amount_actual, errors='coerce')
    lo, hi = bars.raw_low*bars.volume_shares, bars.raw_high*bars.volume_shares
    tol = np.maximum(a.abs()*.005, 100.)
    bad = (~np.isfinite(a)) | (a <= 0) | (a < lo-tol) | (a > hi+tol)
    result = pd.DataFrame({'date': bars.date, 'amount_actual': a.mask(bad), 'amount_masked': bad})
    issues = pd.DataFrame({'date': bars.date, 'source_amount': a, 'lower': lo, 'upper': hi})[bad]
    return result, issues


def run(spec_file='research/asr_v5.json'):
    spec = json.loads((ROOT/spec_file).read_text())
    source, dest = ROOT/spec['data']['base'], ROOT/spec['data']['output']
    manifest = json.loads((source/'manifest.json').read_text())
    if manifest['snapshot_fingerprint'] != spec['data']['snapshot_fingerprint']:
        raise ValueError('Unregistered snapshot')
    dest.mkdir(exist_ok=False)
    (dest/'amount').mkdir()
    files, receipts, issues, rows = {}, {}, [], 0
    for name, sha in manifest['files'].items():
        path = source/'bars'/name
        if digest(path) != sha:
            raise ValueError('Mutated bars: '+name)
        if path.stem == 'sh000300':
            continue
        receipt = source/'raw'/(path.stem+'.json')
        raw = json.loads(receipt.read_text())
        b = pd.read_csv(path, parse_dates=['date'])
        table, bad = validated_amount(b, raw['normalized_raw'])
        target = dest/'amount'/name
        table.to_csv(target, index=False)
        files[name], receipts[receipt.name] = digest(target), digest(receipt)
        issues.extend(dict(symbol=path.stem, date=str(r.date.date()), source_amount=r.source_amount,
                           lower=r.lower, upper=r.upper) for r in bad.itertuples())
        rows += len(b)
    result = dict(status='VALIDATED_WITH_MASKED_AMOUNTS', base_snapshot=manifest['snapshot_fingerprint'],
                  rows=rows, stocks=len(files), masked_rows=len(issues), issues=issues,
                  files=files, raw_receipt_sha256=receipts, spec_sha256=digest(ROOT/spec_file),
                  source_sha256=digest(Path(__file__)), bars_deleted=0, execution_amount_changed=False)
    write_json(dest/'amount_manifest.json', result)
    print(json.dumps({k:v for k,v in result.items() if k not in ['files','raw_receipt_sha256','issues']}))


if __name__ == '__main__':
    run()
