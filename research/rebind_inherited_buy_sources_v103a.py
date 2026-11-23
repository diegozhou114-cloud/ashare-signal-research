"""Add one explicit legal-name identity chain; retain the initial v103 attempt."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

import pymupdf

from research.rebind_inherited_buy_sources_v103 import (
    ROOT, bound, compact, proof_bytes, read, sha, write,
)


def linked_identity_proof(item, symbol, issuer_item, supplement):
    """Only the individually registered no-code PDF may use the exact name link."""
    p, visual = item['original'], item['visual_review']
    assert symbol == supplement['symbol']
    assert p['announcement_id'] == supplement['no_code_announcement_id']
    assert visual['source_file'] == supplement['no_code_source_file']
    assert visual['source_sha256'] == supplement['no_code_source_sha256']
    assert issuer_item['original']['announcement_id'] == supplement['coded_announcement_id']
    assert issuer_item['visual_review']['source_sha256'] == supplement['coded_source_sha256']
    issuer = proof_bytes(issuer_item, symbol)
    assert p['visually_reviewed'] is visual['visually_reviewed'] is True
    assert (p['visual_file'], p['visual_sha256']) == (visual['visual_file'], visual['visual_sha256'])
    assert sha(visual['source_file']) == visual['source_sha256']
    assert sha(visual['visual_file']) == visual['visual_sha256']
    catalog = read(item['catalog_file'])
    assert catalog['directory_complete'] and catalog['symbol'] == symbol
    raw_rows = []
    for page in item['raw_directory_pages']:
        assert sha(page['file']) == page['sha256']
        raw = read(page['file'])
        assert raw['totalAnnouncement'] == catalog['total']
        raw_rows.extend(raw['announcements'])
    assert len(raw_rows) == catalog['total']
    originals = [r for r in raw_rows if r['announcementId'] == p['announcement_id']]
    assert originals and all(r == originals[0] for r in originals)
    original = originals[0]
    day = datetime.fromtimestamp(original['announcementTime'] / 1000, ZoneInfo('Asia/Shanghai')).date().isoformat()
    assert original['secCode'] == symbol[2:] and day == p['published_date']
    assert 'https://static.cninfo.com.cn/' + original['adjunctUrl'] == p['source_url']
    assert item['catalog_row'] in catalog['rows']
    assert item['catalog_row']['announcement_id'] == p['announcement_id']
    assert item['catalog_row']['published_date'] == day and item['catalog_row']['url'] == p['source_url']
    with pymupdf.open(ROOT / visual['source_file']) as doc:
        header = compact(doc[0].get_text())[:350]
        text = compact(doc[p['page'] - 1].get_text())
    with pymupdf.open(ROOT / issuer['source_file']) as doc:
        coded_header = compact(doc[0].get_text())[:350]
    company = supplement['exact_legal_company_name']
    assert company == '唐山冀东装备工程股份有限公司'
    assert company in header and company in coded_header
    assert not re.search(r'(?:证券|股票)代码', header)
    quote = compact(p['quote'])
    assert quote and quote in text
    begin = text.index(quote)
    return dict(announcement_id=p['announcement_id'], page=p['page'], quote=quote,
        start=begin, end=begin + len(quote), compact_page_sha256=hashlib.sha256(text.encode()).hexdigest(),
        source_file=visual['source_file'], source_sha256=visual['source_sha256'],
        visual_file=visual['visual_file'], visual_sha256=visual['visual_sha256'],
        published_date=day, url=p['source_url'], catalog_file=item['catalog_file'],
        issuer_identity_method='RAW_SECURITY_DIRECTORY_AND_EXACT_LEGAL_NAME_TO_CODED_ISSUER_PDF',
        identity_reference=dict(announcement_id=issuer['announcement_id'], source_file=issuer['source_file'],
                                source_sha256=issuer['source_sha256'], exact_legal_company_name=company))


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    plan = read(spec['plan'])
    for p, h in plan['source_files_sha256'].items():
        assert sha(p) == h, p
    assert len(plan['source_plan']) == 37
    public = ROOT / spec['output']
    if public.exists():
        raise FileExistsError('Never overwrite a source binding attempt')
    rows = []
    supplement = spec['identity_supplement']
    for row in plan['source_plan']:
        record = dict(symbol=row['symbol'], target_date=row['target_date'], claim_id=row['claim_id'])
        try:
            proofs = {}
            for role, item in row['proofs'].items():
                if row['claim_id'] == supplement['claim_id'] and role == 'start_evidence':
                    proofs[role] = linked_identity_proof(item, row['symbol'], row['proofs']['issuer_evidence'], supplement)
                else:
                    proofs[role] = proof_bytes(item, row['symbol'])
            record.update(status='PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT',
                bound_basis=bound(row, proofs), proofs=proofs, inherited_visual_reviews_reused=True,
                new_visual_reviews=0, original_signal_pit_available=row['legacy_claim']['original_signal_pit_available'])
        except (AssertionError, KeyError, ValueError) as exc:
            record.update(status='SOURCE_OR_BOUND_REJECTED_KEEP_UNKNOWN', error_type=type(exc).__name__, error=str(exc))
        rows.append(record)
    old = read(spec['initial_binding_output'])
    assert len(old) == len(rows) == 37
    for before, after in zip(old, rows):
        if before['claim_id'] != supplement['claim_id']:
            assert before == after
    groups = {}
    for row in rows:
        if row['status'] == 'PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT':
            groups.setdefault((row['symbol'], row['target_date']), []).append(row)
    facts = [dict(fact_id='v103a_' + symbol + '_' + day, symbol=symbol, exact_opening_date=day,
                  supporting_claim_ids=sorted(r['claim_id'] for r in records), retrospective_only=True,
                  independent_source_audit_required=True, original_signal_or_economics_changed=False)
             for (symbol, day), records in sorted(groups.items(), key=lambda item: (item[0][1], item[0][0]))]
    public.mkdir(parents=True)
    write(public / 'claim_source_bindings.json', rows)
    write(public / 'opening_fact_candidates.json', facts)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), candidate_claim_associations=37, candidate_date_symbols=28,
        source_state_counts=dict(Counter(r['status'] for r in rows)),
        bound_basis_counts=dict(Counter(r['bound_basis'] for r in rows if 'bound_basis' in r)),
        opening_fact_candidates=len(facts), unchanged_initial_accepted_associations=36,
        inherited_visual_reviews_reused=True, new_visual_reviews=0,
        independently_reread_identity_pages=spec['independently_reread_identity_pages'],
        independent_source_audit_required=True, new_http_requests=0, new_classifications=0,
        new_fills=0, new_model_fits=0, qualified_win_rate=None, whole_history_net_metrics=None,
        model_promoted=False, output_sha256={str(p.relative_to(ROOT)): sha(str(p.relative_to(ROOT)))
                                             for p in public.iterdir() if p.is_file()})
    write(public / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
