"""Independent no-sale source audit, reusing frozen independent PDF/catalog checks."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import socket
import subprocess
import sys
from unittest.mock import patch

from research.verify_buy_sources_v103a import ROOT, check_bound, check_source, read, sha


def verify(protocol, audit_protocol):
    spec, contract = read(protocol), read(audit_protocol)
    for p, h in {**spec['frozen_sha256'], **contract['frozen_sha256']}.items():
        assert sha(p) == h, p
    for p in [protocol, audit_protocol, contract['auditor']]:
        assert subprocess.check_output(['git', 'show', 'HEAD:' + p], cwd=ROOT) == (ROOT / p).read_bytes()
    public = ROOT / spec['output']
    for name in ['source_verification.json', 'audited_opening_facts.json']:
        assert not (public / name).exists()
    plan = read(spec['plan'])
    for p, h in plan['source_files_sha256'].items():
        assert sha(p) == h, p
    inventory = read('reports_v3/asr_v105/inherited_no_sale_candidates_20261118/no_sale_evidence_candidates.json')
    expected_keys = {(r['symbol'], r['checked_suspended_date'], c) for r in inventory for c in r['candidate_claim_ids']}
    assert expected_keys == {(r['symbol'], r['target_date'], r['claim_id']) for r in plan['source_plan']}
    inherited = read('research/asr_v64_review_batch16.json')
    legacy = [c for d in inherited['reviewed_dates'] for c in d['claims']]
    records = read(spec['output'] + '/claim_source_bindings.json')
    candidates = read(spec['output'] + '/opening_fact_candidates.json')
    summary = read(spec['output'] + '/summary.json')
    assert len(records) == len(expected_keys) == 17
    assert summary['protocol_sha256'] == sha(protocol)
    assert subprocess.check_output(['git', 'show', summary['registration_commit'] + ':' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in summary['output_sha256'].items():
        assert sha(p) == h, p
    pdfs, groups = {}, {}
    for row, record in zip(plan['source_plan'], records):
        assert row['legacy_claim'] in legacy and row['target_date'] == row['legacy_claim']['start_date']
        assert record['status'] == 'PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT'
        assert record['inherited_visual_reviews_reused'] is True and record['new_visual_reviews'] == 0
        for role, item in row['proofs'].items():
            assert item['original'] == row['legacy_claim'][role]
            assert item['visual_review'] in inherited['visual_reviews']
            check_source(item, record['proofs'][role], row['symbol'], {}, role, pdfs)
        check_bound(row, record)
        assert record['bound_basis'] == 'LITERAL_FIRST_OPEN_ONLY'
        assert record['original_signal_pit_available'] is False
        groups.setdefault((row['symbol'], row['target_date']), []).append(row['claim_id'])
    expected = [dict(fact_id='v106_' + symbol + '_' + day, symbol=symbol, exact_opening_date=day,
                    supporting_claim_ids=sorted(ids), retrospective_only=True,
                    independent_source_audit_required=True, original_signal_or_economics_changed=False)
                for (symbol, day), ids in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0]))]
    assert candidates == expected and len(candidates) == len(pdfs) == 15
    row, record = plan['source_plan'][0], records[0]
    controls = []
    for field, value in [('url', 'https://static.cninfo.com.cn/wrong.pdf'), ('quote', '预计今日停牌')]:
        changed = deepcopy(record['proofs']['start_evidence'])
        changed[field] = value
        try:
            check_source(row['proofs']['start_evidence'], changed, row['symbol'], {}, 'start_evidence', pdfs)
        except AssertionError:
            controls.append(field)
        else:
            raise AssertionError('Missed source mutation ' + field)
    try:
        check_source(row['proofs']['start_evidence'], record['proofs']['start_evidence'], 'sz000001', {}, 'start_evidence', pdfs)
    except AssertionError:
        controls.append('symbol')
    else:
        raise AssertionError('Missed security mutation')
    changed_row, changed_record = deepcopy(row), deepcopy(record)
    changed_row['target_date'] = changed_record['target_date'] = '2000-01-01'
    try:
        check_bound(changed_row, changed_record)
    except AssertionError:
        controls.append('target_date')
    else:
        raise AssertionError('Missed opening date mutation')
    facts = [{**f, 'independent_source_audit_required': False,
              'source_status': 'PASS_ORIGINAL_CATALOG_PDF_IDENTITY_AND_EXACT_OPENING_BOUND',
              'original_signal_pit_available': False, 'actual_broker_or_full_PIT_certified': False} for f in candidates]
    def write(name, value):
        with (public / name).open('x') as out:
            json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write('\n')
    write('audited_opening_facts.json', facts)
    receipt = dict(status='PASS_ALL_17_PRIMARY_SOURCE_ASSOCIATIONS_AND_15_NO_SALE_OPENING_FACTS',
        verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha(contract['auditor']),
        independent_checker_dependency_sha256=sha('research/verify_buy_sources_v103a.py'),
        audit_protocol_sha256=sha(audit_protocol), protocol_sha256=sha(protocol), claim_associations=17,
        exact_opening_facts=15, source_pdfs=len(pdfs), negative_controls_passed=controls,
        inherited_visual_reviews_reused=True, new_visual_reviews=0, imports_producer_classifier_or_executor=False,
        new_http_requests=0, new_classifications=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, audited_opening_facts_sha256=sha(spec['output'] + '/audited_opening_facts.json'))
    write('source_verification.json', receipt)
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Source audit is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        verify(*sys.argv[1:])
