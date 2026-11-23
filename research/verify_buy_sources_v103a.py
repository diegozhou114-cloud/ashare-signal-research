"""Independent pypdf/catalog audit; never imports a producer or an executor."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pymupdf
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def compact(text):
    return ''.join(text.split())


def check_source(item, proof, symbol, supplement, role, pdfs):
    original, visual = item['original'], item['visual_review']
    assert original['visually_reviewed'] is visual['visually_reviewed'] is True
    assert proof['announcement_id'] == original['announcement_id'] == visual['announcement_id']
    assert proof['page'] == original['page'] == visual['page']
    for key in ['source_file', 'source_sha256', 'visual_file', 'visual_sha256']:
        assert proof[key] == visual[key]
    assert original['visual_file'] == visual['visual_file']
    assert original['visual_sha256'] == visual['visual_sha256']
    assert sha(proof['source_file']) == proof['source_sha256']
    assert sha(proof['visual_file']) == proof['visual_sha256']
    catalog = read(item['catalog_file'])
    assert catalog['directory_complete'] and catalog['symbol'] == symbol
    rows = []
    for page in item['raw_directory_pages']:
        assert sha(page['file']) == page['sha256']
        raw = read(page['file'])
        assert raw['totalAnnouncement'] == catalog['total']
        rows.extend(raw['announcements'])
    assert len(rows) == catalog['total'] == len(catalog['rows'])
    assert len({r['announcementId'] for r in rows}) == len(rows)
    assert {r['announcementId'] for r in rows} == {r['announcement_id'] for r in catalog['rows']}
    raw = next(r for r in rows if r['announcementId'] == proof['announcement_id'])
    published = datetime.fromtimestamp(raw['announcementTime'] / 1000, timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
    assert raw['secCode'] == symbol[2:] and published == proof['published_date'] == original['published_date']
    assert proof['url'] == original['source_url'] == 'https://static.cninfo.com.cn/' + raw['adjunctUrl']
    assert proof['catalog_file'] == item['catalog_file']
    assert item['catalog_row'] in catalog['rows']
    assert item['catalog_row']['announcement_id'] == proof['announcement_id']
    assert item['catalog_row']['url'] == proof['url'] and item['catalog_row']['published_date'] == published
    path = proof['source_file']
    if path not in pdfs:
        pdfs[path] = [compact(p.extract_text() or '') for p in PdfReader(ROOT / path).pages]
    header, text = pdfs[path][0][:350], pdfs[path][proof['page'] - 1]
    assert proof['quote'] == compact(original['quote']) and proof['quote'] in text
    with pymupdf.open(ROOT / path) as doc:
        offset_text = compact(doc[proof['page'] - 1].get_text())
    assert proof['compact_page_sha256'] == hashlib.sha256(offset_text.encode()).hexdigest()
    assert offset_text[proof['start']:proof['end']] == proof['quote']
    if 'issuer_identity_method' in proof:
        assert symbol == supplement['symbol'] == 'sz000856' and role == 'start_evidence'
        assert proof['announcement_id'] == supplement['no_code_announcement_id'] == '1203291315'
        assert proof['source_file'] == supplement['no_code_source_file']
        assert proof['source_sha256'] == supplement['no_code_source_sha256']
        ref = proof['identity_reference']
        assert proof['issuer_identity_method'] == 'RAW_SECURITY_DIRECTORY_AND_EXACT_LEGAL_NAME_TO_CODED_ISSUER_PDF'
        assert ref['announcement_id'] == supplement['coded_announcement_id'] == '1203301532'
        assert ref['source_sha256'] == supplement['coded_source_sha256'] == sha(ref['source_file'])
        name = ref['exact_legal_company_name']
        assert name == supplement['exact_legal_company_name'] == '唐山冀东装备工程股份有限公司'
        coded = compact(PdfReader(ROOT / ref['source_file']).pages[0].extract_text() or '')[:350]
        assert name in header and name in coded and not re.search(r'(证券|股票)代码', header)
        assert re.search(r'(证券|股票)代码[：:；;]*000856', coded)
    else:
        assert re.search(r'(证券|股票)代码[：:；;]*' + symbol[2:], header)
    return proof['quote']


def check_bound(row, record):
    claim = row['legacy_claim']
    start, target, end = claim['start_date'], row['target_date'], claim['end_date']
    assert claim['reviewed_as_affirmative_issuer_state'] is True
    assert (record['symbol'], record['target_date'], record['claim_id']) == (row['symbol'], target, row['claim_id'])
    assert record['original_signal_pit_available'] == claim['original_signal_pit_available']
    quotes = {k: v['quote'] for k, v in record['proofs'].items()}
    begin, finish = quotes['start_evidence'], quotes['end_evidence']
    def dates(text):
        return {tuple(map(int, m)) for m in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', text)}
    assert tuple(map(int, start.split('-'))) in dates(begin) and '停牌' in begin
    assert not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若', begin)
    if start == target:
        assert '开市起停牌' in begin and record['bound_basis'] == 'LITERAL_FIRST_OPEN_ONLY'
    else:
        assert start < target < end and claim['end_kind'] == 'RESUMPTION_EXCLUSIVE'
        assert record['proofs']['start_evidence']['source_file'] == record['proofs']['end_evidence']['source_file']
        assert tuple(map(int, end.split('-'))) in dates(finish)
        assert not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若', finish)
        y, m, d = map(int, end.split('-'))
        assert re.search(fr'{y}年{m}月{d}日[^。；;]{{0,30}}(?:复牌|恢复交易)', finish)
        assert record['bound_basis'] == 'STRICT_INTERIOR_SAME_ISSUER_DOCUMENT'


def verify(protocol, audit_protocol):
    spec, contract = read(protocol), read(audit_protocol)
    for p, h in {**spec['frozen_sha256'], **contract['frozen_sha256']}.items():
        assert sha(p) == h, p
    for p in [protocol, audit_protocol, contract['auditor']]:
        assert subprocess.check_output(['git', 'show', 'HEAD:' + p], cwd=ROOT) == (ROOT / p).read_bytes()
    public = ROOT / spec['output']
    assert not (public / 'source_verification.json').exists() and not (public / 'audited_opening_facts.json').exists()
    plan = read(spec['plan'])
    for p, h in plan['source_files_sha256'].items():
        assert sha(p) == h, p
    inherited = read('research/asr_v64_review_batch16.json')
    legacy = [c for d in inherited['reviewed_dates'] for c in d['claims']]
    records = read(spec['output'] + '/claim_source_bindings.json')
    facts = read(spec['output'] + '/opening_fact_candidates.json')
    summary = read(spec['output'] + '/summary.json')
    assert len(records) == len(plan['source_plan']) == 37
    assert summary['protocol_sha256'] == sha(protocol)
    assert subprocess.check_output(['git', 'show', summary['registration_commit'] + ':' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in summary['output_sha256'].items():
        assert sha(p) == h, p
    pdfs, groups = {}, {}
    for row, record in zip(plan['source_plan'], records):
        assert row['legacy_claim'] in legacy
        assert all(p['visual_review'] in inherited['visual_reviews'] for p in row['proofs'].values())
        assert record['status'] == 'PRIMARY_BYTES_BOUND_PENDING_INDEPENDENT_AUDIT'
        assert record['inherited_visual_reviews_reused'] is True and record['new_visual_reviews'] == 0
        for role, item in row['proofs'].items():
            assert item['original'] == row['legacy_claim'][role]
            check_source(item, record['proofs'][role], row['symbol'], spec['identity_supplement'], role, pdfs)
        check_bound(row, record)
        groups.setdefault((row['symbol'], row['target_date']), []).append(row['claim_id'])
    expected = [dict(fact_id='v103a_' + symbol + '_' + day, symbol=symbol, exact_opening_date=day,
                    supporting_claim_ids=sorted(ids), retrospective_only=True,
                    independent_source_audit_required=True, original_signal_or_economics_changed=False)
                for (symbol, day), ids in sorted(groups.items(), key=lambda x: (x[0][1], x[0][0]))]
    assert facts == expected and len(facts) == 28 and len(pdfs) == 32
    controls = []
    index = next(i for i, r in enumerate(records) if r['claim_id'] == spec['identity_supplement']['claim_id'])
    row, record = plan['source_plan'][index], records[index]
    for key, value in [('symbol', 'sz000857'), ('url', 'https://static.cninfo.com.cn/finalpage/2017-04-14/1203291315.PDF')]:
        changed = deepcopy(record['proofs']['start_evidence'])
        symbol = row['symbol']
        if key == 'symbol':
            symbol = value
        else:
            changed[key] = value
        try:
            check_source(row['proofs']['start_evidence'], changed, symbol, spec['identity_supplement'], 'start_evidence', pdfs)
        except AssertionError:
            controls.append(key)
        else:
            raise AssertionError('Missed source mutation ' + key)
    changed = deepcopy(record['proofs']['start_evidence'])
    changed['identity_reference']['exact_legal_company_name'] = '其他股份有限公司'
    try:
        check_source(row['proofs']['start_evidence'], changed, row['symbol'], spec['identity_supplement'], 'start_evidence', pdfs)
    except AssertionError:
        controls.append('exact_legal_company_name')
    else:
        raise AssertionError('Missed legal-name mutation')
    changed = deepcopy(row)
    changed['target_date'] = '2017-04-12'
    other = deepcopy(record)
    other['target_date'] = changed['target_date']
    try:
        check_bound(changed, other)
    except AssertionError:
        controls.append('target_date')
    else:
        raise AssertionError('Missed opening-date mutation')
    audited = [{**f, 'independent_source_audit_required': False,
                'source_status': 'PASS_ORIGINAL_CATALOG_PDF_IDENTITY_AND_EXACT_OPENING_BOUND',
                'original_signal_pit_available': False, 'actual_broker_or_full_PIT_certified': False} for f in facts]
    for row in audited:
        # All inherited facts in this packet were acquired later; no signal-time certification.
        assert all(not r['original_signal_pit_available'] for r in records if r['claim_id'] in row['supporting_claim_ids'])
    def write(name, value):
        with (public / name).open('x') as out:
            json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write('\n')
    write('audited_opening_facts.json', audited)
    receipt = dict(status='PASS_ALL_37_PRIMARY_SOURCE_ASSOCIATIONS_AND_28_EXACT_OPENING_FACTS',
        verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha(contract['auditor']),
        audit_protocol_sha256=sha(audit_protocol), protocol_sha256=sha(protocol),
        claim_associations=len(records), exact_opening_facts=len(facts), source_pdfs=len(pdfs),
        bound_basis_counts=dict(Counter(r['bound_basis'] for r in records)),
        negative_controls_passed=controls, inherited_visual_reviews_reused=True, new_visual_reviews=0,
        independently_reread_identity_pages=spec['independently_reread_identity_pages'],
        imports_producer_classifier_or_executor=False, new_http_requests=0, new_classifications=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
        audited_opening_facts_sha256=sha(spec['output'] + '/audited_opening_facts.json'))
    write('source_verification.json', receipt)
    print(json.dumps(receipt, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Source audit is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        verify(*sys.argv[1:])
