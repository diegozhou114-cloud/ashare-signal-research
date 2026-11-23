"""Census every remaining primary-cost source key against inherited issuer bounds."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

from research.inventory_rejected_buy_sources_v102 import candidate_bound

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    output = ROOT / spec['output']
    if output.exists():
        raise FileExistsError('Never overwrite a no-sale inventory')
    review = read(spec['review'])
    queue = pd.read_csv(ROOT / spec['queue']).fillna('')
    assert len(queue) == 3231 and not queue.duplicated(['date', 'symbol', 'reason']).any()
    assert queue.date.tolist() == sorted(queue.date.tolist())
    observed, rows = defaultdict(Counter), []
    with (gzip.open(ROOT / spec['economic_cases'], 'rt') as original,
          gzip.open(ROOT / spec['parent_classifications'], 'rt') as parent):
        for line in original:
            detail, prior = json.loads(line), json.loads(next(parent))
            assert prior['source_case_line_sha256'] == hashlib.sha256(line.encode()).hexdigest()
            result = prior['result']
            if result['slippage_bps'] != 10 or result['state'] == 'IMMATURE_H5_AT_FROZEN_END':
                continue
            for unknown in result['unknown_execution_inputs']:
                symbol, day, reason = (unknown[k] for k in ['symbol', 'date', 'reason'])
                key = (day, symbol, reason)
                orders = [o for o in detail['orders'] if o['symbol'] == symbol and o['date'] == day]
                sells = [o for o in orders if o['side'] == 'sell' and o['filled_qty'] == 0 and o['reason'] == reason]
                rejected = (len(sells) == 1 and sells[0]['status'] == 'BLOCKED' and
                    all(sells[0][k] is None for k in ['price', 'notional', 'fees', 'cash_after']))
                observed[key]['case_rows'] += 1
                observed[key]['original_zero_sell_case_rows'] += rejected
                observed[key]['original_buy_case_rows'] += any(o['side'] == 'buy' for o in orders)
        assert next(parent, None) is None
    assert set(observed) == {(r.date, r.symbol, r.reason) for r in queue.itertuples()}
    calendar = pd.read_csv(ROOT / spec['calendar']).date.tolist()
    previous = dict(zip(calendar[1:], calendar[:-1]))
    claims = defaultdict(list)
    for day in review['reviewed_dates']:
        for claim in day['claims']:
            claims[day['symbol']].append(claim)
    assert sum(map(len, claims.values())) == 227
    for row in queue.to_dict('records'):
        key = tuple(row[k] for k in ['date', 'symbol', 'reason'])
        counts = observed[key]
        assert counts['case_rows'] == row['affected_case_rows']
        check = previous[row['date']] if row['reason'] == 'MISSING_PREVIOUS_SESSION' else row['date']
        associations = []
        for claim in claims[row['symbol']]:
            if claim['start_date'] <= check <= claim['end_date']:
                associations.append(dict(claim_id=claim['claim_id'], metadata_status=candidate_bound(claim, check),
                    start_date=claim['start_date'], end_date=claim['end_date'], end_kind=claim['end_kind'],
                    original_signal_pit_available=claim['original_signal_pit_available']))
        supported = sorted(c['claim_id'] for c in associations if c['metadata_status'] in spec['candidate_statuses'])
        has_sell = counts['original_zero_sell_case_rows'] > 0 and row['reason'] in spec['allowed_reasons']
        rows.append(dict(**row, checked_suspended_date=check, original_order_counts=dict(counts),
            candidate_claim_ids=supported if has_sell else [], claim_metadata_associations=associations,
            status=('INHERITED_BOUND_AND_ORIGINAL_NO_SALE_CANDIDATE' if has_sell and supported else
                    'ORIGINAL_NO_SALE_WITHOUT_SUPPORTED_BOUND' if has_sell else 'NOT_ORIGINAL_REJECTED_SELL'),
            source_bytes_independently_reverified=False, classification_eligible=False))
    output.mkdir(parents=True)
    write(output / 'no_sale_evidence_candidates.json', rows)
    candidates = [r for r in rows if r['candidate_claim_ids']]
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), source_queue_keys=len(rows), source_primary_case_rows=int(queue.affected_case_rows.sum()),
        original_no_sale_keys=sum(r['original_order_counts'].get('original_zero_sell_case_rows', 0) > 0 for r in rows),
        state_counts=dict(Counter(r['status'] for r in rows)), candidate_keys=len(candidates),
        candidate_primary_no_sale_case_rows=sum(r['original_order_counts'].get('original_zero_sell_case_rows', 0) for r in candidates),
        distinct_candidate_claims=len({c for r in candidates for c in r['candidate_claim_ids']}),
        candidate_claim_associations=sum(len(r['candidate_claim_ids']) for r in candidates),
        candidate_bound_counts=dict(Counter(c['metadata_status'] for r in candidates for c in r['claim_metadata_associations'] if c['claim_id'] in r['candidate_claim_ids'])),
        output_sha256={str((output / 'no_sale_evidence_candidates.json').relative_to(ROOT)):
                       sha(str((output / 'no_sale_evidence_candidates.json').relative_to(ROOT)))},
        metadata_only=True, source_audit_and_economic_audit_required=True,
        queue_order='all chronological remaining primary source keys; never return or score',
        new_http_requests=0, new_classifications=0, new_fills=0, new_model_fits=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    write(output / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
