"""Independent original-PDF, selection and field-scope audit; no executor imports."""
from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('complete_terms_verified', 'account_credit_verified',
    'fractional_allocation_verified', 'new_share_tax_age_verified',
    'pit_identity_verified', 'future_event_completeness_verified', 'broker_reconciled')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def inventory(spec):
    """Rebuild every lead and the earliest-key selection independently."""
    gaps = pd.read_csv(ROOT / spec['interruption_queue']).fillna('')
    gaps = gaps[gaps.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date', 'symbol'])
    assert len(gaps) == spec['expected_record_date_gaps'] == 367
    leads = []
    for file in spec['metadata_files']:
        for n, doc in enumerate(read(file)):
            if not doc.get('symbol') or not doc.get('published_date'): continue
            if not re.search(spec['implementation_title_pattern'], doc.get('title', '')): continue
            for gap in gaps[gaps.symbol.eq(doc['symbol'])].to_dict('records'):
                if abs((date.fromisoformat(doc['published_date']) - date.fromisoformat(gap['date'])).days) > spec['window_calendar_days']: continue
                path = doc.get('source_file') or doc.get('file')
                digest = doc.get('source_sha256') or doc.get('sha256')
                valid = bool(path and (ROOT / path).is_file() and digest and sha(path) == digest)
                leads.append(dict(gap_date=gap['date'], symbol=doc['symbol'], announcement_id=str(doc['announcement_id']),
                    published_date=doc['published_date'], title=doc['title'], metadata_file=file, metadata_row=n,
                    source_file=path, source_sha256=digest, local_hash_verified=valid, issuer_record_date_verified=False))
    leads.sort(key=lambda r: (r['gap_date'], r['symbol'], r['announcement_id'], r['metadata_file'], r['metadata_row']))
    keys = sorted({(r['gap_date'], r['symbol']) for r in leads if r['local_hash_verified']})
    chosen = keys[:spec['review_gap_keys_limit']]
    result = {}
    for r in leads:
        if not r['local_hash_verified'] or (r['gap_date'], r['symbol']) not in chosen: continue
        key = (r['symbol'], r['announcement_id'], r['source_sha256'])
        d = result.setdefault(key, {k:r[k] for k in ('symbol','announcement_id','published_date','title','source_file','source_sha256')} |
            dict(gap_dates=[], metadata_bindings=[]))
        if r['gap_date'] not in d['gap_dates']: d['gap_dates'].append(r['gap_date'])
        d['metadata_bindings'].append(dict(file=r['metadata_file'], row=r['metadata_row']))
    selected = sorted(result.values(), key=lambda r:(min(r['gap_dates']), r['symbol'], r['announcement_id']))
    base = spec['output_directory']
    assert leads == read(base + '/all_metadata_leads.json')
    assert selected == read(base + '/review_documents.json')
    assert len(keys) == 119 and len(chosen) == 20 and len(selected) == 21
    return selected


def flattened(pages):
    chars, positions = [], []
    for page, text in enumerate(pages, 1):
        headers = [m.span() for m in re.finditer(r'第\s*\d+\s*页\s*共\s*\d+\s*页', text)]
        for offset, char in enumerate(text):
            if char.isspace() or any(a <= offset < b for a, b in headers): continue
            chars.append(char); positions.append((page, offset))
    return ''.join(chars), positions


def contextual_proofs(pages, field):
    flat, positions = flattened(pages)
    label = '股权登记日' if field == 'record_date' else r'(?:除权[（(]除息[）)]日|除权除息日|除息日)(?:和现金红利发放日)?'
    proofs = []
    for m in re.finditer(label + r'(?:为)?[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日', flat):
        value = date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        used = positions[m.start():m.end()]
        fragments = []
        for page in dict.fromkeys(p for p, offset in used):
            offsets = [offset for p, offset in used if p == page]
            a, b = min(offsets), max(offsets) + 1
            fragments.append(dict(page=page, start=a, end=b, quote=pages[page - 1][a:b]))
        proofs.append(dict(value=value, fragments=fragments))
    assert proofs, (field, 'No named date context')
    return proofs


def check_facts(bundle, selected, parsed):
    documents, events = bundle['documents'], bundle['events']
    assert len(documents) == len(selected) == 21
    for fact, meta in zip(documents, selected, strict=True):
        assert {k:fact[k] for k in meta} == meta
        pages = parsed[meta['announcement_id']]
        header = re.sub(r'\s', '', pages[0])
        codes = re.findall(r'(?:证券|股票)代码[:：]?(\d{6})', header)
        assert fact['symbol'][2:] in codes
        assert fact['market_scope'] == 'A_SHARE'
        if fact['symbol'] in ('sz000157', 'sh601800', 'sh601939'):
            assert 'A股' in re.sub(r'\s', '', ''.join(pages))
        assert fact['record_date_primary_verified'] is fact['ex_date_primary_verified'] is True
        assert all(fact[k] is False for k in FALSE_FIELDS)
        assert fact['record_date'] < fact['ex_date'] and fact['ex_date'] in fact['gap_dates']
        for field in ('record_date', 'ex_date'):
            expected = contextual_proofs(pages, field)
            assert expected == fact['contextual_date_quotes'][field]
            assert {p['value'] for p in expected} == {fact[field]}, 'Conflicting named dates'
        assert fact['event_key'] == fact['symbol'] + ':' + fact['ex_date']
        role = 'SAME_EVENT_SUBSEQUENT_CONFIRMATION' if meta['announcement_id'] == '63153927' else 'PRIMARY_IMPLEMENTATION'
        assert fact['source_role'] == role
    assert len(events) == len({f['event_key'] for f in documents}) == 20
    expected_events = []
    for key in sorted({f['event_key'] for f in documents}):
        group = [f for f in documents if f['event_key'] == key]
        primary = [f for f in group if f['source_role'] == 'PRIMARY_IMPLEMENTATION']
        assert len(primary) == 1
        p = primary[0]
        assert len({(f['record_date'], f['ex_date']) for f in group}) == 1
        expected_events.append({k:p[k] for k in ('event_key','symbol','record_date','ex_date')} |
            dict(primary_announcement_id=p['announcement_id'],
                confirmation_announcement_ids=[f['announcement_id'] for f in group if f not in primary],
                record_date_primary_verified=True, ex_date_primary_verified=True, complete_terms_verified=False))
    assert events == expected_events


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items(): assert sha(path) == digest, path
    selected = inventory(read(spec['inventory_protocol']))
    manifest, receipt, bundle = read(spec['page_manifest']), read(spec['visual_receipt']), read(spec['source_facts'])
    assert receipt['page_manifest_sha256'] == sha(spec['page_manifest'])
    assert [r['document'] for r in manifest['documents']] == selected
    assert len(receipt['documents']) == len(selected)
    parsed, page_count, sheet_count = {}, 0, 0
    for entry, reviewed in zip(manifest['documents'], receipt['documents'], strict=True):
        meta = entry['document']
        assert sha(meta['source_file']) == meta['source_sha256']
        assert reviewed['announcement_id'] == meta['announcement_id']
        assert reviewed['source_file'] == meta['source_file'] and reviewed['source_sha256'] == meta['source_sha256']
        texts = [p.extract_text() or '' for p in PdfReader(ROOT / meta['source_file']).pages]
        assert len(texts) == len(entry['pages']) == len(reviewed['pages'])
        for text, page, check in zip(texts, entry['pages'], reviewed['pages'], strict=True):
            assert (ROOT / page['text_file']).read_bytes() == text.encode()
            assert sha(page['text_file']) == page['text_sha256']
            assert sha(page['visual_file']) == page['visual_sha256']
            assert page['visually_reviewed'] is False
            assert check == dict(page, visually_reviewed=True)
        assert reviewed['reading_sheets'] == entry['reading_sheets']
        assert [n for s in entry['reading_sheets'] for n in s['pages']] == list(range(1, len(texts) + 1))
        for sheet in entry['reading_sheets']: assert sha(sheet['file']) == sheet['sha256']
        parsed[meta['announcement_id']] = texts
        page_count += len(texts); sheet_count += len(entry['reading_sheets'])
    assert page_count == receipt['reviewed_pages'] == 68
    assert sheet_count == receipt['reviewed_sheets'] == 22 and receipt['reviewed_documents'] == 21
    check_facts(bundle, selected, parsed)
    controls = []
    changes = [('symbol', 'sh000000'), ('record_date', '2013-06-19'), ('ex_date', '2013-06-22'),
        ('published_date', '2013-06-18'), ('metadata_bindings', []), ('source_role', 'SAME_EVENT_SUBSEQUENT_CONFIRMATION')]
    for field, value in changes:
        altered = deepcopy(bundle); altered['documents'][0][field] = value
        controls.append((field, altered))
    for field in FALSE_FIELDS:
        altered = deepcopy(bundle); altered['documents'][0][field] = True
        controls.append(('prohibited_upgrade_' + field, altered))
    for field, value in [('quote','假引文'), ('start',0), ('page',4)]:
        altered = deepcopy(bundle); altered['documents'][0]['contextual_date_quotes']['record_date'][0]['fragments'][0][field] = value
        controls.append(('wrong_' + field, altered))
    altered = deepcopy(bundle); altered['events'].append(deepcopy(altered['events'][0]))
    controls.append(('count_followup_as_second_event', altered))
    for name, altered in controls:
        try: check_facts(altered, selected, parsed)
        except (AssertionError, KeyError, ValueError): continue
        raise AssertionError('Negative control accepted: ' + name)
    audit = dict(status='PASS_V116_ALL367_INVENTORY_21_PDFS_68_PAGES_20_PRIMARY_DATE_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol), auditor_sha256=sha(__file__),
        all_record_gaps_checked=367, gaps_with_local_leads=119, selected_gap_keys=20,
        source_documents=21, source_pages=68, reading_sheets=22, verified_date_events=bundle['events'],
        source_facts_sha256=sha(spec['source_facts']), visual_receipt_sha256=sha(spec['visual_receipt']),
        negative_controls_rejected=[name for name, altered in controls], imports_producer_or_executor=False,
        date_only_certification=True, complete_terms_certified=0, new_http_requests=0, new_account_replays=0,
        qualified_win_rate=None, model_promoted=False)
    with (ROOT / spec['output']).open('x') as f:
        json.dump(audit, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')
    print(json.dumps({k:v for k,v in audit.items() if k != 'verified_date_events'}, ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
