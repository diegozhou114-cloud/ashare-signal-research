"""Reconstruct the bounded exchange search from saved responses, without network."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlparse

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT / 'reports_v3/asr_v47'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    protocol = json.loads((ROOT/'research/asr_v47_collection_protocol.json').read_text())['blocker_search']
    amendment = json.loads((ROOT/'research/asr_v47_audit_amendment.json').read_text())
    for name, commit in [('research/asr_v47_collection_protocol.json', '4cd6a22'),
                         ('research/asr_v47_audit_amendment.json', 'd6add0e')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name], cwd=ROOT)
    requests = json.loads((PUB/'official_search/requests.json').read_text())
    before = json.loads((PUB/'official_search/requests_before_amendment.json').read_text())
    assert requests[:len(before)] == before
    assert len(requests) == 23 <= protocol['maximum_requests']
    hosts = set(protocol['approved_source_hosts']) | {amendment['added_official_host']}
    counts = Counter(json.dumps(r['key']) for r in requests)
    assert max(counts.values()) <= protocol['attempts_per_unique_request']
    for r in requests:
        p = ROOT/r['file']
        assert r['state'] == 'RESPONSE' and sha(p) == r['sha256']
        assert p.stat().st_size == r['bytes']
        assert urlparse(r['key'][1]).hostname in hosts
        assert r['is_pdf'] == p.read_bytes().startswith(b'%PDF')
    status = Counter(r['status_code'] for r in requests)
    assert status == {200:19, 404:4}
    directories = []
    for index, symbol, total in [(16,'sh600535',8),(18,'sz002385',17),(20,'sz002524',16)]:
        r = requests[index]
        raw = (ROOT/r['file']).read_text()
        if index == 16:
            assert raw.startswith('asr_v47(') and raw.endswith(')')
            body = json.loads(raw[len('asr_v47('):-1])
            query = parse_qs(urlparse(r['key'][1]).query)
            assert query['SECURITY_CODE'] == [symbol[2:]]
            assert [query['START_DATE'][0],query['END_DATE'][0]] == protocol['execution_window']
            assert body['pageHelp']['pageNo'] == body['pageHelp']['pageCount'] == 1
            assert body['pageHelp']['total'] == total
            assert body['result'] == body['pageHelp']['data']
            rows = [row for group in body['result'] for row in group]
            assert all(row['SECURITY_CODE'] == symbol[2:] for row in rows)
            normalized = [dict(id=row['ORG_BULLETIN_ID'],date=row['SSEDATE'],title=row['TITLE'],
                               attachment=row['URL']) for row in rows]
        else:
            body = json.loads(raw)
            query = json.loads(r['key'][2])
            assert query['stock'] == [symbol[2:]] and query['seDate'] == protocol['execution_window']
            assert query['pageNum'] == 1 and body['announceCount'] == total < query['pageSize']
            rows = body['data']
            assert all(row['secCode'] == [symbol[2:]] for row in rows)
            normalized = [dict(id=str(row['annId']),date=row['publishTime'][:10],title=row['title'],
                               attachment=row['attachPath']) for row in rows]
        assert len(normalized) == len({row['id'] for row in normalized}) == total
        assert all(protocol['execution_window'][0] <= row['date'] <= protocol['execution_window'][1]
                   for row in normalized)
        distributions = [row for row in normalized if '实施' in row['title'] and
                         any(word in row['title'] for word in ['权益分派','利润分配'])]
        assert len(distributions) == 1
        corrections = [row for row in normalized if '更正' in row['title'] or '补充' in row['title']]
        assert [row['id'] for row in corrections] == (['62464473'] if index == 20 else [])
        directories.append(dict(symbol=symbol,window=protocol['execution_window'],request_file=r['file'],
            request_sha256=r['sha256'],complete_returned_page_set=True,rows=normalized,
            implementation_entries=distributions,correction_or_supplement_titles=corrections,
            scope='Complete returned directory in this window; not proof of worldwide absence'))
    docs = {d['announcement_id']:d for d in json.loads((PUB/'documents.json').read_text())}
    copies = []
    for request_index, ident, directory_index in [(21,'62512726',1),(22,'62512358',2)]:
        r, d = requests[request_index], docs[ident]
        entry = directories[directory_index]['implementation_entries'][0]
        assert entry['id'] == ident and entry['date'] == d['published_date']
        assert urlparse(r['key'][1]).path == entry['attachment']
        assert r['is_pdf'] and (ROOT/r['file']).read_bytes() == (ROOT/d['source_file']).read_bytes()
        text = [p.extract_text() or '' for p in PdfReader(ROOT/r['file']).pages]
        assert text == [p['text'] for p in d['pages']]
        copies.append(dict(announcement_id=ident,source_file=r['file'],source_sha256=r['sha256'],
            exact_primary_pdf_match=True,exact_text_match=True,pages=len(text),
            new_visual_review=False,distinct_author_evidence=False,settlement_gap_resolved=False))
    denied = requests[19]
    entry = directories[0]['implementation_entries'][0]
    assert urlparse(denied['key'][1]).path == entry['attachment']
    challenge = (ROOT/denied['file']).read_text()
    assert denied['status_code'] == 200 and not denied['is_pdf']
    assert 'arg1' in challenge and 'acw_sc__v2' in challenge
    assert sum(r['is_pdf'] for r in requests) == len(copies) == 2 <= protocol['maximum_pdf_documents']
    result = dict(status='PASS_BOUNDED_OFFICIAL_SEARCH_AUDIT_ONLY',http_requests=len(requests),
        http_status_counts=dict(status),real_pdf_responses=2,exact_same_author_copies=copies,
        directories=directories,directory_rows=sum(len(d['rows']) for d in directories),
        pdf_url_returned_challenge=dict(file=denied['file'],sha256=denied['sha256'],bytes=denied['bytes'],
            js_executed=False,pdf_evidence_accepted=False),
        initial_requests_without_saved_headers=len([r for r in before if 'request_headers' not in r]),
        header_limit='First six historical requests did not persist headers; do not reconstruct them as observed',
        search_conclusion='No distribution correction identified in these returned title lists; unrelated correction62464473 concerns a funds supervision agreement. No global absence claim.',
        resolved_persistent_blockers=[],unresolved_persistent_blockers=[
            'sz002385 account fractional allocation','sh600535 precise credit and bonus tax terms',
            'sz002524 implementation header code conflicts with directory'],
        new_replay_run=False,new_pnl_computed=False,qualified_win_rate=None,
        inputs_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'official_search/requests.json',PUB/'documents.json']})
    with (PUB/'official_search/verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS 23 HTTP receipts; 3 directories/41 rows; 2 identical issuer copies; 1 challenge rejected; 0 blockers resolved')


if __name__ == '__main__':
    verify()
