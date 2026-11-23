"""Audit complete cached page coverage, quotations and non-trade date roles."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads((ROOT / path).read_bytes())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact(text):
    return re.sub(r'\s+', '', text)


def run():
    contract_path = 'research/asr_v76_context_integrity_contract.json'
    contract = load(contract_path)
    registration = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', contract_path], cwd=ROOT).decode().strip()
    for path in [contract_path, *contract['implementation_sha256']]:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    for path, digest in {**contract['input_sha256'], **contract['implementation_sha256']}.items():
        assert sha(path) == digest, path
    spec_path = 'research/asr_v76_suspension_context_scope.json'
    spec = load(spec_path)
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    links = load('reports_v3/asr_v73/directory_leads/cached_source_links.json')
    prior72 = load('reports_v3/asr_v72/page_manifest.json')
    prior74 = load('reports_v3/asr_v74/page_manifest.json')
    seen = {(p['announcement_id'], p['source_sha256']) for p in prior72['pages']}
    seen.update((d['announcement_id'], d['sha256']) for d in prior74['documents'])
    expected = {(p['announcement_id'], p['actual_sha256']) for p in links if 'NON_PDF' not in p['state']} - seen
    assert {(d['announcement_id'], d['sha256']) for d in spec['documents']} == expected
    assert len(expected) == 5
    manifest = load(spec['manifest'])
    assert manifest['protocol_sha256'] == sha(spec_path)
    assert manifest['page_count'] == len(manifest['pages']) == 9
    texts, pages = {}, {}
    for doc in spec['documents']:
        assert sha(doc['file']) == doc['sha256']
        extracted = [p.extract_text() or '' for p in PdfReader(ROOT / doc['file']).pages]
        group = [p for p in manifest['pages'] if p['announcement_id'] == doc['announcement_id']]
        assert len(group) == len(extracted) == doc['page_count']
        for n, (text, page) in enumerate(zip(extracted, group), 1):
            assert page['page'] == n and page['source_file'] == doc['file']
            assert page['source_sha256'] == doc['sha256']
            assert (ROOT / page['text_file']).read_bytes() == text.encode('utf-8')
            for field in ['text', 'image']:
                assert sha(page[field + '_file']) == page[field + '_sha256']
            key = (doc['announcement_id'], n)
            texts[key], pages[key] = text, page
    review = load(contract['review_file'])
    assert review['page_manifest_sha256'] == sha(spec['manifest'])
    assert review['protocol_sha256'] == sha(spec_path)
    assert len(review['visual_pages']) == 9
    for a, b in zip(review['visual_pages'], manifest['pages']):
        assert {k:v for k,v in a.items() if k != 'full_page_text_and_visually_read'} == b
        assert a['full_page_text_and_visually_read'] is True
    claims = {c['claim_id']:c for c in review['claims']}
    assert len(claims) == 11
    for claim in claims.values():
        key = (claim['announcement_id'], claim['page'])
        page = pages[key]
        assert texts[key][claim['start']:claim['end']] == claim['quote']
        for field in ['source_file','source_sha256','text_file','text_sha256','image_file','image_sha256']:
            assert claim[field] == page[field]
    dates = ['2015-09-10','2015-09-17','2015-09-24','2015-10-08','2015-10-15']
    assert [p['date'] for p in review['announced_suspension_points']] == dates
    for point in review['announced_suspension_points']:
        assert point['symbol'] == 'sz002639' and point['covers_unmentioned_sessions'] is False
        assert point['historical_explanation_only'] is True
        assert point['original_signal_pit_recertified'] is False
        assert '002639' in claims[point['issuer_proof']]['quote']
        text = compact(claims[point['state_proof']]['quote'])
        y, m, d = map(int, point['date'].split('-'))
        assert f'{y}年{m}月{d}日' in text and '停牌' in text
        assert point['constraint'] == 'DO_NOT_INFER_EXECUTION_ON_ANNOUNCED_SUSPENSION_DATE'
    previous_path = 'reports_v3/asr_v75/legal_visual_review.json'
    assert review['previous_review_file'] == previous_path and review['previous_review_sha256'] == sha(previous_path)
    assert len(load(previous_path)['events']) == 17
    role = review['rights_execution_date_roles']
    old = load(previous_path)['events'][9]
    for name, old_name in [('announced_record_date','record_date'),('announced_ex_date','ex_date'),
                          ('announced_share_credit_date','share_credit_date_announced'),('announced_first_trading_date','first_trading_date_announced')]:
        assert role[name] == old['fields'][old_name]['value']
    assert role['announced_first_trading_date'] in dates
    assert role['can_infer_fill_from_announced_listing_date'] is False
    assert role['conditional_resumption_date'] == '2015-10-09'
    for field in ['realized_resumption_date','record_date_account_quantity','actual_share_credit_date','actual_exit_fill_date']:
        assert role[field] is None
    for name in ['new_http_requests','new_market_requests','new_fills','new_account_replays','new_exact_candidate_events_verified']:
        assert review[name] == 0
    assert review['qualified_win_rate'] is review['whole_history_net_metrics'] is None
    for base in [spec['preserve_base_commit'], spec['preserve_previous_head']]:
        diff = subprocess.check_output(['git','diff','--name-status',base],cwd=ROOT).decode().splitlines()
        assert all(line.startswith('A\t') for line in diff)
    protected = load('data_research/asr_v64/continuation_v75_legal_visual_audited.json')
    for path,digest in protected['protected_code_sha256'].items():
        assert sha(path) == digest
    assert sha('research/macos_sim_probe.swift') == protected['unrelated_swift_sha256']
    receipt = dict(status='PASS',audited_at=datetime.now(timezone.utc).isoformat(),pdfs_checked=5,
        pages_reextracted_and_images_hash_checked=9,exact_text_spans_checked=11,
        announced_suspension_points=5,unmentioned_sessions_interpolated=0,
        announcement_listing_is_not_fill=True,previous17_candidates_preserved_by_hash=True,
        old_tests_rerun=0,old_auditors_rerun=0,new_http_requests=0,new_market_requests=0,
        new_fills=0,new_account_replays=0,qualified_win_rate=None,whole_history_net_metrics=None,
        review_sha256=sha(contract['review_file']),verifier_sha256=sha('research/verify_suspension_context_v76.py'))
    with (ROOT / contract['receipt_file']).open('x') as handle:
        json.dump(receipt,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    run()
