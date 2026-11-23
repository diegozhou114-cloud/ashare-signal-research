"""Independently rebuild selection, raw PDFs, renders and named A-share dates."""
from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys

import pandas as pd
import pymupdf as fitz
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('complete_terms_verified', 'account_credit_verified',
    'fractional_allocation_verified', 'new_share_tax_age_verified',
    'pit_identity_verified', 'future_event_completeness_verified', 'broker_reconciled')


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact(text):
    text = re.sub(r'(?m)^\s*(?:\d+|第\s*\d+\s*页\s*/?\s*共\s*\d+\s*页)\s*$','',text)
    return re.sub(r'\s','',text)


def selection(spec):
    gaps = pd.read_csv(ROOT / spec['interruption_queue']).fillna('')
    gaps = gaps[gaps.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date','symbol'])
    assert len(gaps) == spec['expected_record_date_gaps'] == 326
    leads = []
    for file in spec['metadata_files']:
        for n,doc in enumerate(read(file)):
            if not doc.get('symbol') or not doc.get('published_date'): continue
            if not re.search(spec['implementation_title_pattern'],doc.get('title','')): continue
            for gap in gaps[gaps.symbol.eq(doc['symbol'])].to_dict('records'):
                if abs((date.fromisoformat(doc['published_date'])-date.fromisoformat(gap['date'])).days) > spec['window_calendar_days']: continue
                path = doc.get('source_file') or doc.get('file')
                digest = doc.get('source_sha256') or doc.get('sha256')
                valid = bool(path and (ROOT / path).is_file() and digest and sha(path) == digest)
                leads.append(dict(gap_date=gap['date'],symbol=doc['symbol'],announcement_id=str(doc['announcement_id']),
                    published_date=doc['published_date'],title=doc['title'],metadata_file=file,metadata_row=n,
                    source_file=path,source_sha256=digest,local_hash_verified=valid,issuer_record_date_verified=False))
    leads.sort(key=lambda r:(r['gap_date'],r['symbol'],r['announcement_id'],r['metadata_file'],r['metadata_row']))
    keys = sorted({(r['gap_date'],r['symbol']) for r in leads if r['local_hash_verified']})
    chosen = keys[:spec['review_gap_keys_limit']]
    documents = {}
    for r in leads:
        if not r['local_hash_verified'] or (r['gap_date'],r['symbol']) not in chosen: continue
        key = r['symbol'],r['announcement_id'],r['source_sha256']
        d = documents.setdefault(key,{k:r[k] for k in ('symbol','announcement_id','published_date','title','source_file','source_sha256')} |
            dict(gap_dates=[],metadata_bindings=[]))
        if r['gap_date'] not in d['gap_dates']: d['gap_dates'].append(r['gap_date'])
        d['metadata_bindings'].append(dict(file=r['metadata_file'],row=r['metadata_row']))
    selected = sorted(documents.values(),key=lambda r:(min(r['gap_dates']),r['symbol'],r['announcement_id']))
    assert leads == read(spec['output_directory'] + '/all_metadata_leads.json')
    assert selected == read(spec['output_directory'] + '/review_documents.json')
    assert len(leads) == 172 and len(keys) == 79 and len(chosen) == 40 and len(selected) == 42
    return selected,chosen


def quote_text(items, pages):
    assert items
    assert [(q['page'], q['start']) for q in items] == sorted({(q['page'], q['start']) for q in items})
    result = ''
    for q in items:
        assert all(type(q[k]) is int for k in ('page', 'start', 'end'))
        assert 1 <= q['page'] <= len(pages)
        text = pages[q['page'] - 1]
        assert 0 <= q['start'] < q['end'] <= len(text)
        assert text[q['start']:q['end']] == q['quote']
        result += compact(q['quote'])
    return result


def named_dates(text, field, shanghai, explicit_a):
    if shanghai:
        header = r'股份类别股权登记日最后交易日?除权（息）日'
        extra = r'(新增无限售条件流通股份上市日)?'
        day = r'(\d{4})/(\d{1,2})/(\d{1,2})'
        prefix = header + extra + r'现金红利发放日Ａ股'
        values = []
        # Separate table variants prevent optional columns changing date roles.
        for m in re.finditer(prefix, text):
            columns = 4 if m.group(1) else 3
            row = re.match(day + '－' + day + day * (columns - 2) + r'(?![0-9/])', text[m.end():])
            assert row, ('incomplete named A-share date row', text[m.start():m.end()+100])
            offset = 0 if field == 'record_date' else 3
            values.append(date(*map(int, row.groups()[offset:offset+3])).isoformat())
        return set(values)
    label = '股权登记日' if field == 'record_date' else '除权除息日'
    if explicit_a:
        label = 'A股' + label
    pattern = label + r'(?:为)?[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日'
    return {date(*map(int, m.groups())).isoformat() for m in re.finditer(pattern, text)}


def facts_check(bundle, selected, chosen, parsed):
    assert len(bundle['documents']) == len(selected) == 42
    for fact, meta in zip(bundle['documents'], selected, strict=True):
        assert {k:fact[k] for k in meta} == meta
        aid = meta['announcement_id']; pages = parsed[aid]
        full = ''.join(map(compact, pages))
        assert fact['symbol'][2:] in re.findall(r'(?:证券|股票)代码[:：]?(\d{6})', compact(pages[0]))
        assert fact['market_scope'] == 'A_SHARE' and all(fact[k] is False for k in FALSE_FIELDS)
        role = ('CONTEXT_ONLY_BOND_CONVERSION_NOTICE' if aid == '1206350392' else
            'SAME_EVENT_TAX_CORRECTION_NOT_DATE_REVISION' if aid == '1208019389' else 'PRIMARY_IMPLEMENTATION')
        assert fact['source_role'] == role and fact['adopted_for_event'] is (role == 'PRIMARY_IMPLEMENTATION')
        if role != 'PRIMARY_IMPLEMENTATION':
            assert all(k not in fact for k in ('record_date', 'ex_date', 'event_key'))
            assert fact['contextual_date_quotes'] == {}
            assert fact['record_date_primary_verified'] is fact['ex_date_primary_verified'] is False
            assert fact['context_quotes'] == [dict(page=i, start=0, end=len(t), quote=t) for i,t in enumerate(pages, 1)]
            context = quote_text(fact['context_quotes'], pages)
            assert context == full
            if aid == '1206350392':
                assert fact['associated_primary_announcement_id'] == '1206365161'
                assert '113011' in context and '191011' in context and '2019年6月18日' in context
                assert '转股' in context and '2019年6月19日' in context
            else:
                assert fact['associated_primary_announcement_id'] == '1208002176'
                assert '2020-053' in context and '现更正如下：' in context
                before, after = context.split('现更正如下：')
                assert '扣税后每股实际派发现金红利为0.90元' in before
                assert '扣税后每股实际派发现金红利为0.45元' in after
                assert '以上更正不改变公司2019年年度权益分派的实施。' in after
            continue
        is_shanghai, explicit_a = fact['symbol'].startswith('sh'), aid == '1208036376'
        for field in ('record_date', 'ex_date'):
            assert named_dates(full, field, is_shanghai, explicit_a) == {fact[field]}, (aid, field)
            proofs = fact['contextual_date_quotes'][field]; assert proofs
            for proof in proofs:
                assert named_dates(quote_text(proof['fragments'], pages), field, is_shanghai, explicit_a) == {fact[field]}, (aid, field, 'quote')
        assert fact['record_date'] < fact['ex_date'] and fact['published_date'] <= fact['record_date']
        assert fact['event_key'] == fact['symbol'] + ':' + fact['ex_date']
        assert fact['record_date_primary_verified'] is fact['ex_date_primary_verified'] is True
        assert fact['ex_date'] in fact['gap_dates']
        if explicit_a:
            assert 'H股股东的权益分派另见本公司H股公告。' in full
            assert 'A股全体股东' in full
        if aid == '1205966440':
            assert '2018年03月29日' in full and fact['record_date'] == '2019-04-08'
        if aid == '1207931025':
            assert (fact['record_date'], fact['ex_date']) == ('2020-06-24', '2020-06-29')
    expected = [{k:d[k] for k in ('event_key', 'symbol', 'record_date', 'ex_date')} |
        dict(primary_announcement_id=d['announcement_id'], confirmation_announcement_ids=[],
            associated_context_announcement_ids=[x['announcement_id'] for x in bundle['documents']
                if x.get('associated_primary_announcement_id') == d['announcement_id']],
            record_date_primary_verified=True, ex_date_primary_verified=True, complete_terms_verified=False)
        for d in bundle['documents'] if d['adopted_for_event']]
    assert bundle['events'] == sorted(expected, key=lambda e:e['event_key'])
    assert len(expected) == len({e['event_key'] for e in expected}) == 40
    assert sorted((e['ex_date'], e['symbol']) for e in expected) == chosen
    assert bundle['new_http_requests'] == bundle['new_account_replays'] == bundle['new_model_fits'] == 0
    assert bundle['qualified_win_rate'] is None


def render_check(entry):
    meta = entry['document']
    with fitz.open(ROOT / meta['source_file']) as pdf:
        for page, saved in zip(pdf, entry['pages'], strict=True):
            rendered = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
            original = fitz.Pixmap(str(ROOT / saved['visual_file']))
            assert (original.width, original.height, original.n, original.samples) == (
                rendered.width, rendered.height, rendered.n, rendered.samples)
    for index, saved in enumerate(entry['reading_sheets']):
        with fitz.open() as sheet:
            page = sheet.new_page(width=1200, height=1734)
            for offset, source in enumerate(entry['pages'][index*4:index*4+4]):
                left = 7 + offset % 2 * 600; top = 24 + offset // 2 * 867
                page.insert_image(fitz.Rect(left, top, left+586, top+826), filename=str(ROOT / source['visual_file']))
                page.insert_text((left, top-8), f'{meta["announcement_id"]} page {source["page"]}', fontsize=10)
            rendered = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
            original = fitz.Pixmap(str(ROOT / saved['file']))
            assert (original.width, original.height, original.n, original.samples) == (
                rendered.width, rendered.height, rendered.n, rendered.samples)


def negative_controls(bundle, selected, chosen, parsed):
    controls = []
    def add(name, changed):
        assert changed != bundle, ('ineffective control', name)
        try:
            facts_check(changed, selected, chosen, parsed)
        except (AssertionError, KeyError, ValueError):
            controls.append(name)
            return
        raise AssertionError('Accepted negative control: ' + name)
    for field, value in [('symbol', 'sh000000'), ('published_date', '2017-01-01'),
        ('source_role', 'CONTEXT_ONLY_BOND_CONVERSION_NOTICE'), ('metadata_bindings', [])]:
        changed = deepcopy(bundle); changed['documents'][0][field] = value; add(field, changed)
    for field in FALSE_FIELDS:
        changed = deepcopy(bundle); changed['documents'][0][field] = True; add('false_upgrade_' + field, changed)
    for i, fact in enumerate(bundle['documents']):
        if not fact['adopted_for_event']:
            changed = deepcopy(bundle); changed['documents'][i]['adopted_for_event'] = True
            add(fact['announcement_id'] + '_context_adoption', changed)
            continue
        for field in ('record_date', 'ex_date'):
            changed = deepcopy(bundle); changed['documents'][i][field] = '2000-01-01'
            add(fact['announcement_id'] + '_' + field, changed)
    for field, value in [('quote', '伪造引文'), ('start', 0), ('end', 1), ('page', 2)]:
        changed = deepcopy(bundle)
        q = changed['documents'][0]['contextual_date_quotes']['record_date'][0]['fragments'][0]
        if field == 'page': value = 2 if q['page'] == 1 else 1
        q[field] = value; add('quote_' + field, changed)
    for aid, field, value in [('1204926967', 'ex_date', '2018-05-18'),
        ('1204982730', 'ex_date', '2018-05-31'), ('1205966440', 'record_date', '2018-03-29'),
        ('1207931025', 'record_date', '2020-06-28'), ('1208002176', 'ex_date', '2020-07-13'),
        ('1208036376', 'market_scope', 'H_SHARE')]:
        changed = deepcopy(bundle)
        next(d for d in changed['documents'] if d['announcement_id'] == aid)[field] = value
        add(aid + '_column_or_scope_confusion', changed)
    changed = deepcopy(bundle); changed['events'].append(deepcopy(changed['events'][0])); add('duplicate_event', changed)
    return controls


def run(protocol):
    def forbidden(*args, **kwargs):
        raise AssertionError('Network disabled for independent source audit')
    socket.create_connection = socket.getaddrinfo = socket.socket = forbidden
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    inventory = read(spec['inventory_protocol'])
    for path, digest in {**inventory['frozen_sha256'], **spec['frozen_sha256']}.items():
        assert sha(path) == digest, path
    selected, chosen = selection(inventory)
    manifest, receipt, bundle = read(spec['page_manifest']), read(spec['visual_receipt']), read(spec['source_facts'])
    assert receipt['page_manifest_sha256'] == sha(spec['page_manifest'])
    assert bundle['protocol_sha256'] == sha(spec['review_protocol'])
    assert [d['document'] for d in manifest['documents']] == selected
    parsed = {}; page_count = sheet_count = 0
    for entry, reviewed in zip(manifest['documents'], receipt['documents'], strict=True):
        meta = entry['document']; assert sha(meta['source_file']) == meta['source_sha256']
        assert {k:reviewed[k] for k in ('announcement_id', 'source_file', 'source_sha256')} == {
            k:meta[k] for k in ('announcement_id', 'source_file', 'source_sha256')}
        texts = [p.extract_text() or '' for p in PdfReader(ROOT / meta['source_file']).pages]
        assert len(texts) == len(entry['pages']) == len(reviewed['pages'])
        for number, (text, saved, review) in enumerate(zip(texts, entry['pages'], reviewed['pages'], strict=True), 1):
            assert (ROOT / saved['text_file']).read_bytes() == text.encode('utf-8')
            assert saved['page'] == number
            assert sha(saved['text_file']) == saved['text_sha256'] and sha(saved['visual_file']) == saved['visual_sha256']
            assert saved['visually_reviewed'] is False and review == dict(saved, visually_reviewed=True)
        assert reviewed['reading_sheets'] == entry['reading_sheets']
        assert [n for s in entry['reading_sheets'] for n in s['pages']] == list(range(1, len(texts)+1))
        for s in entry['reading_sheets']:
            assert sha(s['file']) == s['sha256']
        render_check(entry)
        parsed[meta['announcement_id']] = texts
        page_count += len(texts); sheet_count += len(entry['reading_sheets'])
    assert page_count == receipt['reviewed_pages'] == 131 and sheet_count == receipt['reviewed_sheets'] == 43
    assert len(selected) == receipt['reviewed_documents'] == 42
    facts_check(bundle, selected, chosen, parsed)
    controls = negative_controls(bundle, selected, chosen, parsed)
    result = dict(status='PASS_V134_326_GAPS_42_PDFS_131_PAGES_40_DATE_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol), auditor_sha256=sha(__file__),
        all_record_gaps_checked=326, gaps_with_local_leads=79, selected_gap_keys=40,
        source_documents=42, source_pages=131, reading_sheets=43, page_and_sheet_pixels_rebuilt=True,
        verified_date_events=bundle['events'], source_facts_sha256=sha(spec['source_facts']),
        visual_receipt_sha256=sha(spec['visual_receipt']), context_only_bond_notices=1,
        tax_corrections_not_extra_date_events=1, negative_controls_rejected=controls,
        imports_producer_or_executor=False, socket_and_dns_disabled=True, date_only_certification=True,
        complete_terms_certified=0, new_http_requests=0, new_account_replays=0, new_model_fits=0,
        qualified_win_rate=None, model_promoted=False)
    with (ROOT / spec['output']).open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')
    print({k:v for k,v in result.items() if k not in ('verified_date_events', 'negative_controls_rejected')}, flush=True)
    print('Negative controls rejected:', len(controls), flush=True)


if __name__ == '__main__':
    run(sys.argv[1])

