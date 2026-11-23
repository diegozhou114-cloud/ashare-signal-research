"""Check provenance and financial boundaries; visual meaning remains manual."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = 'research/asr_v75_visual_integrity_contract.json'


def load(path):
    return json.loads((ROOT / path).read_bytes())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run():
    contract = load(CONTRACT)
    registration = subprocess.check_output(
        ['git', 'log', '-1', '--format=%H', '--', CONTRACT], cwd=ROOT
    ).decode().strip()
    for path in [CONTRACT, *contract['implementation_sha256']]:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    for path, digest in {**contract['input_sha256'], **contract['implementation_sha256']}.items():
        assert sha(path) == digest, path
    spec_path = 'research/asr_v75_full_legal_visual_scope.json'
    spec = load(spec_path)
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    manifest = load(spec['manifest'])
    assert manifest['protocol_sha256'] == sha(spec_path)
    assert sha(manifest['source_file']) == manifest['source_sha256']
    assert len(PdfReader(ROOT / manifest['source_file']).pages) == 31
    assert [p['page'] for p in manifest['pages']] == spec['visual_review_pages'] == list(range(1, 32))
    assert manifest['new_pages_rendered'] == 30 and manifest['reused_cover_images'] == 1
    review = load(contract['review_file'])
    assert review['protocol_sha256'] == sha(spec_path)
    assert review['page_manifest_sha256'] == sha(spec['manifest'])
    assert len(review['page_review']) == 31
    for page, note in zip(manifest['pages'], review['page_review']):
        for field in ['page', 'text_file', 'text_sha256', 'image_file', 'image_sha256']:
            assert note[field] == page[field], (page['page'], field)
        assert sha(page['text_file']) == page['text_sha256']
        assert sha(page['image_file']) == page['image_sha256']
        assert (ROOT / page['image_file']).read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        assert note['full_page_visually_read'] is True and note['topic']
        assert note['explicit_rights_schedule_seen'] is False
    claims = review['claims']
    assert len(claims) == 6 and len({q['claim_id'] for q in claims}) == 6
    for claim in claims:
        page = manifest['pages'][claim['page'] - 1]
        for field in ['source_file', 'source_sha256']:
            assert claim[field] == manifest[field]
        for field in ['image_file', 'image_sha256']:
            assert claim[field] == page[field]
        assert claim['method'] == 'MANUAL_VISUAL_TRANSCRIPTION'
        assert claim['machine_verified_against_extracted_text'] is False
        assert claim['quote'] and claim['role']
    previous = load('reports_v3/asr_v74/source_context_review.json')
    assert review['previous_review_sha256'] == sha('reports_v3/asr_v74/source_context_review.json')
    assert review['events'] == previous['events'] and len(review['events']) == 17
    assert review['historical_context'] == previous['historical_context']
    context = review['legal_opinion_context']
    assert context['source_signed_date'] == '2016-05-17'
    assert context['catalog_published_date'] == '2016-05-18'
    assert context['planned_shareholder_meeting_date'] == '2016-05-27'
    assert context['financing_floor_before'] == '21.97'
    assert context['proposed_financing_floor_after'] == '17.50'
    assert context['shareholder_approval_still_required'] is True
    assert context['conditional_rights_clause_is_actual_event_proof'] is False
    assert context['merger_issue_prices_replaced'] is False
    assert context['original_signal_pit_recertified'] is False
    for field in ['actual_record_date', 'actual_ex_date', 'actual_cash_credit_date',
                  'actual_share_credit_date', 'new_cash_per_share', 'bonus_per_share', 'transfer_per_share']:
        assert context[field] is None, field
    assert review['scope_conclusions']['no_mention_proves_no_period_rights'] is False
    assert review['scope_conclusions']['machine_semantic_verification'] is False
    for key in ['new_http_requests', 'new_market_requests', 'new_fills', 'new_account_replays', 'new_exact_candidate_events_verified']:
        assert review[key] == 0, key
    assert review['qualified_win_rate'] is review['whole_history_net_metrics'] is None
    assert review['status'] == 'PAPER_ONLY_BLOCKED'
    for base in [spec['preserve_base_commit'], spec['preserve_previous_head']]:
        diff = subprocess.check_output(['git', 'diff', '--name-status', base], cwd=ROOT).decode().splitlines()
        assert all(line.startswith('A\t') for line in diff), base
    protected = load('data_research/asr_v64/continuation_v72_local_rights_audited.json')
    for path, digest in protected['protected_code_sha256'].items():
        assert sha(path) == digest, path
    assert sha('research/macos_sim_probe.swift') == protected['unrelated_swift_sha256']
    receipt = dict(status='PASS', audited_at=datetime.now(timezone.utc).isoformat(),
        source_pdfs_checked=1, source_page_count=31, image_hashes_checked=31,
        original_text_hashes_checked=31, full_page_visual_review_records=31,
        manual_visual_quotations=6, machine_semantic_verification=False,
        previous_candidate_records_preserved=17, previous_cash_context_preserved=True,
        new_exact_candidate_events_verified=0, new_http_requests=0, new_market_requests=0,
        new_fills=0, new_account_replays=0, old_tests_rerun=0, old_auditors_rerun=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        protected_code_hashes_checked=len(protected['protected_code_sha256']),
        review_sha256=sha(contract['review_file']), verifier_sha256=sha('research/verify_legal_visual_v75.py'),
        limitation='Provenance and structural checks pass. Manual visual transcription and document absence conclusions are not independently machine-semantic verified.')
    with (ROOT / contract['receipt_file']).open('x') as handle:
        json.dump(receipt, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
