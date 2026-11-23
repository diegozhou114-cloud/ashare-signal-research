"""Inventory all inherited BUY-opening evidence candidates, without classifying PnL."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def dated(text, day):
    return tuple(map(int, day.split('-'))) in [tuple(map(int, t)) for t in
        re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', ''.join(text.split()))]


def candidate_bound(claim, day):
    """Metadata triage only. A later independent source review must validate it."""
    start, end = claim['start_date'], claim['end_date']
    if not start <= day <= end:
        return 'OUTSIDE_REVIEWED_BOUND'
    if claim['end_kind'] == 'RESUMPTION_EXCLUSIVE' and day == end:
        return 'RESUMPTION_BOUNDARY_REQUIRES_QUOTE'
    begin = ''.join(claim['start_evidence']['quote'].split())
    finish = ''.join(claim['end_evidence']['quote'].split())
    literal_open = dated(begin, start) and '开市起停牌' in begin
    if not dated(begin, start) or '停牌' not in begin:
        return 'START_LITERAL_NEEDS_PRIMARY_RECHECK'
    if day == start:
        if not literal_open:
            return 'FIRST_OPEN_NOT_LITERAL'
        # Confirmation of this opening needs no extrapolation to later dates.
        return 'LITERAL_FIRST_OPEN_CANDIDATE'
    if claim['end_kind'] == 'RESUMPTION_EXCLUSIVE':
        expected = re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若', finish)
        if not (dated(finish, end) and '复牌' in finish and expected is None):
            return 'RESUMPTION_LITERAL_NEEDS_PRIMARY_RECHECK'
        return 'STRICT_INTERIOR_CANDIDATE'
    if claim['end_kind'] == 'CONFIRMED_THROUGH_INCLUSIVE':
        if not ('截至' in finish and dated(finish, end) and '停牌' in finish):
            return 'CONTINUATION_LITERAL_NEEDS_PRIMARY_RECHECK'
        return 'CONFIRMED_THROUGH_CANDIDATE'
    return 'UNSUPPORTED_BOUND_KIND'


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    output = ROOT / spec['output']
    if output.exists():
        raise FileExistsError('Do not overwrite inventory')
    review = read(spec['review'])
    raw = pd.read_csv(ROOT / spec['queue']).fillna('')
    assert raw['date'].tolist() == sorted(raw['date'].tolist())
    entries = raw[raw.reason.eq('ENTRY_BAR_MISSING')].sort_values(['date', 'symbol'])
    assert not entries.duplicated(['date', 'symbol']).any()
    claims, ids = [], set()
    for row in review['reviewed_dates']:
        for claim in row['claims']:
            assert claim['claim_id'] not in ids
            ids.add(claim['claim_id'])
            assert claim['reviewed_as_affirmative_issuer_state'] is True
            assert claim['start_date'] <= claim['end_date']
            claims.append(dict(symbol=row['symbol'], reviewed_exact_date=row['exact_date'], claim=claim))
    assert len(review['reviewed_dates']) == 316 and len(claims) == 227
    records = []
    for row in entries.to_dict('records'):
        associated = [c for c in claims if c['symbol'] == row['symbol']
                      and c['claim']['start_date'] <= row['date'] <= c['claim']['end_date']]
        candidates = []
        for item in associated:
            c = item['claim']
            candidates.append(dict(claim_id=c['claim_id'], status=candidate_bound(c, row['date']),
                start_date=c['start_date'], end_date=c['end_date'], end_kind=c['end_kind'],
                original_signal_pit_available=c['original_signal_pit_available'],
                evidence={k: c[k] for k in ('issuer_evidence', 'start_evidence', 'end_evidence')},
                source_bytes_reverified_this_inventory=False, eligible_for_classification=False))
        supported = [c for c in candidates if c['status'] in spec['candidate_statuses']]
        records.append(dict(**row, status='METADATA_CANDIDATE_REQUIRES_PRIMARY_BINDING' if supported else
                            'NO_SUPPORTED_METADATA_BOUND_KEEP_UNKNOWN', candidates=candidates,
                            candidate_claim_ids=[c['claim_id'] for c in supported],
                            execution_order_reverified_this_inventory=False, net_metrics_unchanged=True))
    output.mkdir(parents=True)
    write(output / 'entry_evidence_candidates.json', records)
    # This summary contains no return, score, training label or PnL calculation.
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), reviewed_dates=316, inherited_claims=227,
        unique_entry_date_symbols=len(records), original_primary_entry_case_rows=int(entries.affected_case_rows.sum()),
        state_counts=dict(Counter(r['status'] for r in records)),
        candidate_bound_counts=dict(Counter(c['status'] for r in records for c in r['candidates'])),
        primary_candidate_case_rows=sum(r['affected_case_rows'] for r in records if r['candidate_claim_ids']),
        candidate_file_sha256=sha(str((output / 'entry_evidence_candidates.json').relative_to(ROOT))),
        queue_order='date,symbol; never return or score', metadata_only=True,
        source_bytes_independently_reverified=False, no_automatic_execution_exemption=True,
        new_http_requests=0, new_classifications=0, new_fills=0, new_model_fits=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    write(output / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
