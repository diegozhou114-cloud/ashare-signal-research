"""All80 unknown-terms census; a bounded post-distribution-capital proof screen."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import pandas as pd
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
INPUTS = dict(
    queue='reports_v3/asr_v137a/modern_rights_audit_20261119/interruption_queue.csv',
    prior_facts='reports_v3/asr_v136a/complete_rights_sources_20261119/source_facts.json',
    prior_audit='reports_v3/asr_v136a/complete_rights_sources_20261119/source_verification.json',
    parent_continuation='data_research/asr_v64/continuation_v137_modern_rights_20261119.json',
    page_manifest='reports_v3/asr_v126/record_date_pages_20261119/page_manifest.json',
    visual_receipt='reports_v3/asr_v126/primary_record_dates_20261119/visual_review_receipt.json')
DOCUMENT_BUNDLES = [
    'reports_v3/asr_v118a/complete_rights_sources_20261118/source_facts.json',
    'reports_v3/asr_v128/complete_rights_sources_20261119/source_facts.json',
    'reports_v3/asr_v134/primary_record_dates_20261119/source_facts.json']
POST = r'本次权益分派(?:实施)?后，公司(?:总股本(?:和股本结构)?|股本情况)不发生变动。'
EXCLUDE = r'注销|缩股|减资|回购|合并|抵销|抵消|抵扣|对冲|增发|配股|送股|送红|转增|转赠'


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    p = ROOT / path; p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')


def run():
    docs = {}
    for path in DOCUMENT_BUNDLES:
        for d in read(path)['documents']: docs[d['announcement_id']] = d
    prior = read(INPUTS['prior_facts'])['readiness']
    reviews = {(r['symbol'], r['record_date']):(n, r) for n, r in enumerate(prior) if not r['complete_terms_verified']}
    queue = pd.read_csv(ROOT / INPUTS['queue']).fillna('')
    queue = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date', 'symbol'])
    targets, used, selected = [], {}, []
    for r in queue.to_dict('records'):
        index, review = reviews[(r['symbol'], r['date'])]
        inherited = review.get('inherited_review', review)
        ids = inherited.get('announcement_ids') or [inherited['primary_announcement_id']]
        ident = inherited.get('primary_announcement_id', ids[0]); texts = {}
        for aid in ids:
            d = docs[aid]; assert sha(d['source_file']) == d['source_sha256']
            texts[aid] = ''.join(''.join((p.extract_text() or '').split()) for p in PdfReader(ROOT / d['source_file']).pages)
            used[aid] = d
        text = texts[ident]
        post = re.findall(POST, text); excluded = sorted(set(re.findall(EXCLUDE, ''.join(texts.values()))))
        primary_implementation = bool(re.search(r'(?:权益分派|利润分配).*?实施公告', text[:300]))
        ready = bool(post) and not excluded and primary_implementation
        t = dict(symbol=r['symbol'], record_date=r['date'], ex_date=review['ex_date'],
            prior_review_index=index, announcement_ids=ids, primary_announcement_id=ident,
            post_distribution_capital_statements=post, excluded_capital_or_component_terms=excluded,
            implementation_title_verified=primary_implementation, selected_for_financial_review=ready)
        targets.append(t)
        if ready: selected.append(ident)
    assert len(targets) == 80
    assert selected == ['1201212512', '1201624384']
    inventory = 'reports_v3/asr_v138/registered_cash_conservation_inventory_20261119.json'
    write(inventory, dict(targets=targets, documents=list(used.values()), selected_documents=selected,
        selected_by='All80 current date/security gaps, chronological. Full associated-source text screen; same-event explicit post-distribution capital unchanged and no offset/component terms. No model results or returns read.',
        outside_screen_financial_completeness_certified=False))
    files = set(INPUTS.values()) | set(DOCUMENT_BUNDLES) | {inventory,
        'research/register_cash_conservation_v138.py', 'research/record_cash_conservation_v138.py'}
    for d in used.values():
        files.add(d['source_file'])
        for p in d.get('pages', []):
            if 'text_file' in p: files.add(p['text_file'])
            if 'visual_file' in p: files.add(p['visual_file'])
        files.update(b['file'] for b in d.get('metadata_bindings', []))
    manifest = read(INPUTS['page_manifest'])
    for p in manifest['documents']:
        if p['document']['announcement_id'] in selected:
            files.update(s['file'] for s in p['reading_sheets'])
    write('research/asr_v138_cash_conservation_review.json', dict(
        phase='v138-all80-census-post-distribution-capital-conservation-two-cash-events',
        registered_at=datetime.now(timezone.utc).isoformat(), **INPUTS, document_bundles=DOCUMENT_BUNDLES,
        inventory=inventory, post_statement_pattern=POST, excluded_pattern=EXCLUDE,
        output_directory='reports_v3/asr_v138/cash_conservation_sources_20261119',
        frozen_sha256={p:sha(p) for p in sorted(files)},
        rules=[
            'A same-event implementation explicitly states that capital after this distribution does not change. A pre-implementation unchanged statement is insufficient.',
            'Only complete positive cash implementation with no share issuance, share reduction, cancellation, repurchase or offset term anywhere in the associated full texts enters this domain.',
            'Within the closed same-event distribution scope, bonus and transfer issued shares are nonnegative and their total increment is0; derive both0. This is derived joint-zero, never a literal0 cell or a broker receipt.',
            'A potential offset, another capital-changing component, conflicting supplement, unsupported title or missing statement leaves unknown.',
            'Bind cash, ordinary individual initial net, natural-period supplements, FIFO, record/ex/pay clocks and positive base to original PDF/UTF8 offsets; distinguish legacy and modern by record date.',
            'No share-credit/listing date is invented for pure cash. No signal-PIT or actual credit/tax/fractional/new-share-age certification.'],
        expected_targets=80, expected_selected_documents=2, expected_selected_pages=5,
        maximum_http_requests=0, new_account_replays=0, qualified_win_rate=None))
    print(dict(targets=len(targets), documents_screened=len(used), selected=selected, frozen_files=len(files)))


if __name__ == '__main__': run()
