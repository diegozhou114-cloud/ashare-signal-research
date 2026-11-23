"""Exercise the new three-source client on fixed live Shanghai/Shenzhen controls."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_akshare_v80 import committed
from asr_forward_v53 import current_session, feature_row
from asr_market_data_v145 import ASRDataClient, PROVIDERS, PRICE_COLUMNS, TENCENT
from asr_sina_factors_v79 import canonical_bars, normalize_factor_response


def run(protocol):
    path = ROOT / protocol
    committed(path)
    spec = json.loads(path.read_bytes())
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Changed pilot input: ' + name)
    current_session(spec['day'], datetime.now(timezone.utc))
    output = ROOT / spec['data_directory']
    report = ROOT / spec['report_directory']
    output.mkdir(parents=True, exist_ok=False)
    report.mkdir(parents=True, exist_ok=False)
    client = ASRDataClient(output)
    records = []
    for target in spec['targets']:
        symbol = target['symbol']
        row = client.fetch(symbol, spec['start'], spec['day'])
        route = json.loads((output/'vendor'/symbol/'route.json').read_bytes())
        details = dict(source=row, route=route)
        if row['ok']:
            current = pd.read_parquet(row['bars'])
            last = target['reference_day']
            reference = pd.read_parquet(ROOT / target['reference'])
            events = normalize_factor_response((ROOT/target['factor_reference']).read_text(), symbol)
            a = current[current.date.le(last)].reset_index(drop=True)
            b = canonical_bars(reference, events, last)
            if not a.date.equals(b.date):
                raise ValueError('Live history date coverage changed relative to reference')
            differences = ((a[[*PRICE_COLUMNS,'volume','amount']] - b[[*PRICE_COLUMNS,'volume','amount']]).abs().max()).to_dict()
            x, x_reason = feature_row(a, last)
            y, y_reason = feature_row(b, last)
            features = {} if x is None or y is None else (x-y).abs().iloc[0].dropna().to_dict()
            features = {k:float(v) for k,v in features.items() if v != 0}
            details.update(current_session=current.date.iloc[-1], overlap_rows=len(a), absolute_raw_deviations=differences,
                overlap_feature_changes=features,max_absolute_feature_change=max(features.values(),default=0.),
                same_overlap_feature_eligibility=x_reason==y_reason, common_feature_count=None if x is None else len(x.columns))
        records.append(details)
    calls = len(list(output.rglob('http/*/request.json')))
    if calls > spec['maximum_http_requests']:
        raise ValueError('Pilot request budget exceeded')
    report_data = dict(protocol_sha256=sha(path),provider_order=PROVIDERS,records=records,
        market_http_requests=calls,complete_current_sources=sum(r['source']['ok'] for r in records),
        tencent_selected=sum(r['source']['raw_provider']==TENCENT for r in records),
        complete_universe_validated=False,qualified_win_rate=None)
    write_json(report/'summary.json',report_data)
    print({k:v for k,v in report_data.items() if k != 'records'})


if __name__ == '__main__':
    run(sys.argv[1])
