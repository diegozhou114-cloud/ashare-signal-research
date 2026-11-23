"""Bind the entire v105 no-sale candidate packet to inherited primary bytes."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess
import sys

from research.rebind_inherited_buy_sources_v103 import ROOT, bound, proof_bytes, read, sha, write


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    plan = read(spec['plan'])
    for p, h in plan['source_files_sha256'].items():
        assert sha(p) == h, p
    assert len(plan['source_plan']) == 17
    public = ROOT / spec['output']
    if public.exists():
        raise FileExistsError('Never overwrite a source binding attempt')
    records, groups = [], {}
    for row in plan['source_plan']:
        record = dict(symbol=row['symbol'], target_date=row['target_date'], claim_id=row['claim_id'])
        try:
            proofs = {role: proof_bytes(item, row['symbol']) for role, item in row['proofs'].items()}
            record.update(status='PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT', bound_basis=bound(row, proofs),
                proofs=proofs, inherited_visual_reviews_reused=True, new_visual_reviews=0,
                original_signal_pit_available=row['legacy_claim']['original_signal_pit_available'])
            groups.setdefault((row['symbol'], row['target_date']), []).append(row['claim_id'])
        except (AssertionError, KeyError, ValueError) as exc:
            record.update(status='SOURCE_OR_BOUND_REJECTED_KEEP_UNKNOWN', error_type=type(exc).__name__, error=str(exc))
        records.append(record)
    facts = [dict(fact_id='v106_' + symbol + '_' + day, symbol=symbol, exact_opening_date=day,
                  supporting_claim_ids=sorted(ids), retrospective_only=True, independent_source_audit_required=True,
                  original_signal_or_economics_changed=False)
             for (symbol, day), ids in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0]))]
    public.mkdir(parents=True)
    write(public / 'claim_source_bindings.json', records)
    write(public / 'opening_fact_candidates.json', facts)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), candidate_claim_associations=len(records), candidate_date_symbols=15,
        source_state_counts=dict(Counter(r['status'] for r in records)), opening_fact_candidates=len(facts),
        inherited_visual_reviews_reused=True, new_visual_reviews=0, independent_source_audit_required=True,
        new_http_requests=0, new_classifications=0, new_fills=0, new_model_fits=0, qualified_win_rate=None,
        whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)): sha(str(p.relative_to(ROOT))) for p in public.iterdir() if p.is_file()})
    write(public / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
