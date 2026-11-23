"""Verify the post-run source debugging examples without fitting or labels."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'reports_v3/asr_v82/factor_parity_20261117'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify():
    path = PUBLIC / 'upfrac_source_sensitivity.json';trace = json.loads(path.read_text())
    count,disagreements = 0,[]
    for item in trace['traces']:
        reference,independent = item['reference'],item['independent']
        assert sha(ROOT / reference['bars']) == reference['bars_sha256']
        assert sha(ROOT / independent['file']) == independent['sha256']
        payload = json.loads(gzip.decompress((ROOT / independent['file']).read_bytes()))
        assert payload['symbol'] == item['symbol'] and payload['error_code'] == '0'
        factors = pd.DataFrame(payload['rows'],columns=payload['fields'])
        factors['factor'] = pd.to_numeric(factors.backAdjustFactor,errors='raise')
        bars = pd.read_parquet(ROOT / reference['bars'])
        bars = bars[bars.date.between('2025-01-01',trace['comparison_day'])].reset_index(drop=True)
        left = bars[['date']].assign(date=pd.to_datetime(bars.date))
        right = factors[['factor']].assign(date=pd.to_datetime(factors.dividOperateDate))
        aligned = pd.merge_asof(left,right,on='date',direction='backward')
        assert aligned.factor.notna().all()
        bars['independent_factor'] = aligned.factor.to_numpy()
        bars['independent_close'] = bars.raw_close*bars.independent_factor
        bars['sina_return'] = bars.close.pct_change(fill_method=None)
        bars['independent_return'] = bars.independent_close.pct_change(fill_method=None)
        bars['sina_up'],bars['independent_up'] = bars.sina_return.gt(0),bars.independent_return.gt(0)
        expected = bars.tail(20)[list(item['tail20'][0])].reset_index(drop=True)
        actual = pd.DataFrame(item['tail20'])
        pd.testing.assert_frame_equal(actual,expected,check_exact=True)
        count += len(actual)
        for row in actual[actual.sina_up.ne(actual.independent_up)].to_dict('records'):
            disagreements.append(dict(symbol=item['symbol'],date=row['date'],sina_return=row['sina_return'],independent_return=row['independent_return']))
    assert len(trace['traces']) == 4 and count == 80 and len(disagreements) == 4
    assert trace['new_http_requests'] == trace['new_training_runs'] == 0
    assert not trace['model_promoted'] and trace['qualified_win_rate'] is None
    output = dict(status='PASS_POSTRUN_RAW_FACTOR_UPFRAC_TRACES',verified_at=datetime.now(timezone.utc).isoformat(),
        verifier_sha256=sha(Path(__file__)),trace_sha256=sha(path),source_rows_checked=count,sign_disagreements=disagreements,
        scope='Four post-run debugging examples; no exhaustive count, predictive accuracy or model-selection evidence.',qualified_win_rate=None)
    with (PUBLIC / 'upfrac_trace_audit.json').open('x') as f:
        json.dump(output,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':
    verify()
