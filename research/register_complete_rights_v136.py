"""Freeze all82 known-record gaps and a literal-zero source screen; no returns."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = 'reports_v3/asr_v136/complete_rights_sources_20261119'
INPUTS = dict(
    queue='reports_v3/asr_v135/record_date_audit_20261119/interruption_queue.csv',
    prior_source_facts='reports_v3/asr_v128/complete_rights_sources_20261119/source_facts.json',
    prior_source_audit='reports_v3/asr_v128/complete_rights_sources_20261119/source_verification.json',
    date_facts='reports_v3/asr_v134/primary_record_dates_20261119/source_facts.json',
    date_audit='reports_v3/asr_v134/primary_record_dates_20261119/source_verification.json',
    visual_receipt='reports_v3/asr_v134/primary_record_dates_20261119/visual_review_receipt.json',
    page_manifest='reports_v3/asr_v132/record_date_pages_20261119/page_manifest.json',
    parent_continuation='data_research/asr_v64/continuation_v135_date_replay_20261119.json')


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    file = ROOT / path
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def run():
    prior, dates, manifest = map(read, (INPUTS['prior_source_facts'], INPUTS['date_facts'], INPUTS['page_manifest']))
    old = {(r['symbol'], r['record_date']):r for r in prior['readiness'] if not r['complete_terms_verified']}
    fresh = {(r['symbol'], r['record_date']):r for r in dates['events']}
    packets = {p['document']['announcement_id']:p for p in manifest['documents']}
    queue = pd.read_csv(ROOT / INPUTS['queue']).fillna('')
    gaps = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date', 'symbol'])
    targets, selected = [], []
    for row in gaps.to_dict('records'):
        key = row['symbol'], row['date']
        if key in old:
            target = dict(symbol=key[0], record_date=key[1], ex_date=old[key]['ex_date'],
                review_origin='INHERIT_V128_UNKNOWN', prior_review_index=prior['readiness'].index(old[key]))
        else:
            event = fresh[key]; ident = event['primary_announcement_id']; packet = packets[ident]
            text = ''.join(''.join((ROOT / p['text_file']).read_bytes().decode('utf-8').split()) for p in packet['pages'])
            # A narrow, preregistered triage domain, not a claim that other
            # documents have no possible table or associated-source proof.
            hits = re.findall(r'送红股0股|不送红股', text)
            selected_here = bool(hits) and '本次实施的分配方案与股东大会审议通过的分配方案一致' in text
            target = dict(symbol=key[0], record_date=key[1], ex_date=event['ex_date'],
                primary_announcement_id=ident, review_origin='V134_DATES_LITERAL_ZERO_SCREEN',
                literal_zero_hits=hits, selected_for_complete_financial_review=selected_here)
            if selected_here: selected.append(ident)
        targets.append(target)
    assert len(targets) == 82 and len(old) == 42 and len(fresh) == 40
    assert selected == ['1204982636', '1205033567']
    inventory = 'reports_v3/asr_v136/registered_complete_terms_inventory_20261119.json'
    write(inventory, dict(targets=targets, inherited_unknown_reviews=42, new_date_events_screened=40,
        selected_documents=selected, selected_by='All82 chronological record/security census; among40 newly date-audited events, literal no-bonus plus explicit unchanged adoption. Never read model results or returns.',
        other_source_domains_rejected=False, other38_financial_reviews_complete=False))
    files = set(INPUTS.values()) | {inventory, 'research/register_complete_rights_v136.py', 'research/record_complete_rights_v136.py'}
    for packet in manifest['documents']:
        files.add(packet['document']['source_file'])
        for page in packet['pages']: files.update((page['text_file'], page['visual_file']))
        files.update(s['file'] for s in packet['reading_sheets'])
    spec = dict(phase='v136-all82-census-two-explicit-zero-modern-issuer-sources',
        registered_at=datetime.now(timezone.utc).isoformat(), **INPUTS, inventory=inventory,
        output_directory=PUB, frozen_sha256={p:sha(p) for p in sorted(files)},
        acceptance_rules=[
            'Certify issuer terms only: A shares, ordinary unrestricted individual; preserve publication versus board-footer dates.',
            'Explicit zero bonus in approved plan plus explicit identical implementation; no omitted component as zero; no new conservation proof.',
            'Bind implementation cash/transfer, ordinary-person no-upfront-withholding, SHORT/MEDIUM supplement and FIFO to original UTF8 offsets.',
            'Named record/ex/pay/credit/listing dates independently parsed; do not turn listing into credit.',
            'Preserve fractional allocation and new-share tax age unknown. Aggregate integer capital table does not certify individual allocation.',
            'Source certification does not implement or approve the modern ledger, certify broker receipts, PIT completeness or win rate.'],
        expected_targets=82, expected_selected_documents=2, expected_selected_pages=6,
        new_http_requests=0, new_account_replays=0, new_model_fits=0)
    write('research/asr_v136_complete_rights_review.json', spec)
    print(dict(targets=len(targets), selected=selected, frozen_files=len(files)))


if __name__ == '__main__': run()
