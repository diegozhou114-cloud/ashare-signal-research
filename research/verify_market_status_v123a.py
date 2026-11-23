"""Offline original-byte audit of missing-current-bar status evidence."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def committed(path, commit='HEAD'):
    assert subprocess.check_output(['git', 'show', commit + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes(), path


def run(protocol):
    spec = read(protocol); committed(protocol)
    for name, digest in spec['frozen_sha256'].items():
        assert sha(name) == digest, name
    parent = read(spec['inherited_state']); preserved = {}
    for group in ['artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256']:
        for name, digest in parent[group].items():
            assert sha(name) == digest, name
            if name in preserved:
                assert preserved[name] == digest, name
            preserved[name] = digest
    assert sha('research/macos_sim_probe.swift') == parent['unrelated_swift_sha256']
    directory_rows, http_requests, originals = 0, 0, {}
    for plan in spec['catalog_protocols']:
        contract = read(plan); receipt = read(contract['report_directory'] + '/collection.json')
        committed(plan, receipt['registration_commit'])
        assert receipt['protocol_sha256'] == sha(plan) and receipt['directory_complete'] and receipt['source_stop'] is None
        catalog = read(contract['data_directory'] + '/catalog.json')
        files = sorted((ROOT / contract['data_directory'] / 'http').glob('*.json'))
        assert len(files) == receipt['http_requests'] == 1
        wire = read(str(files[0].relative_to(ROOT)))
        assert wire['method'] == 'POST' and wire['url'] == contract['endpoint'] and wire['status'] == 200
        assert wire['data']['stock'] == contract['task']['symbol'][2:] + ',' + contract['org_id']
        assert wire['data']['seDate'] == contract['task']['query_start'] + '~' + contract['task']['query_end']
        assert sha(wire['file']) == wire['sha256']
        body = read(wire['file']); raw = body.get('announcements') or []
        assert body['totalAnnouncement'] == len(raw) == catalog['total'] == len(catalog['rows'])
        for item, saved in zip(raw, catalog['rows']):
            assert item['secCode'] == saved['symbol'][2:] and item['announcementId'] == saved['announcement_id']
            assert item['announcementTitle'] == saved['title'] and item['announcementTime'] == saved['announcement_time_ms']
            assert 'https://static.cninfo.com.cn/' + item['adjunctUrl'] == saved['url']
            originals[saved['announcement_id']] = saved
        directory_rows += len(raw); http_requests += len(files)
    assert directory_rows == 17 and len(originals) == 17
    review = read(spec['primary_review']); pages = 0
    for plan in spec['document_protocols']:
        contract = read(plan); receipt = read(contract['report_directory'] + '/collection.json')
        committed(plan, receipt['registration_commit'])
        assert receipt['protocol_sha256'] == sha(plan)
        for row in receipt['results']:
            document = row.get('document') or next(d for d in contract['documents'] if d['announcement_id'] == row['announcement_id'])
            assert document == originals[document['announcement_id']] and row['ok']
            response = row['response']
            assert response['http_status'] == 200 and response['sha256'] == sha(response['file'])
            saved = review['documents'][document['announcement_id']]
            texts = [p.extract_text() or '' for p in PdfReader(ROOT / saved['file']).pages]
            assert saved['file'] == response['file'] and sha(saved['file']) == saved['sha256'] == response['sha256']
            assert texts == [p['text'] for p in saved['pages']]
            pages += len(texts)
        http_requests += len(receipt['results'])
    assert len(review['documents']) == 5
    assert [r['symbol'] for r in review['records']] == spec['symbols']
    assert sum(len(r['primary_refs']) for r in review['records']) == 6
    for record in review['records']:
        assert record['day_evidence_available_before_old_signal'] is False
        for reference in record['primary_refs']:
            assert sha(reference['source_file']) == reference['source_sha256']
            page = review['documents'][reference['announcement_id']]['pages'][reference['page'] - 1]['text']
            assert page[reference['start']:reference['end']] == reference['quote']
    visual_pages = 0
    for manifest in review['visual_manifests']:
        for page in read(manifest):
            assert sha(page['file']) == page['sha256']
            # Re-render original source/page using the same independently installed
            # Poppler, comparing actual PNG bytes rather than a manifest claim.
            rendered = subprocess.check_output(['pdftoppm', '-r', '90', '-png', '-f', str(page['page']),
                '-l', str(page['page']), '-singlefile', str(ROOT / page['source'])])
            assert hashlib.sha256(rendered).hexdigest() == page['sha256']
            visual_pages += 1
    assert pages == visual_pages == 19
    probe = read(spec['snapshot_protocol']); packet = read(probe['report_directory'] + '/collection.json')
    wire = packet['receipt']; assert wire['ok'] and wire['http_status'] == 200 and wire['params'] == probe['params']
    assert packet['protocol_sha256'] == sha(spec['snapshot_protocol']) and sha(wire['file']) == wire['sha256']
    committed(spec['snapshot_protocol'], packet['registration_commit'])
    payload = read(wire['file']); rows = payload['result']['data']
    assert payload['success'] and payload['result']['pages'] == 1 and len(rows) == payload['result']['count'] == 8
    # Verify the claimed SDK request equivalence without issuing HTTP. The frozen
    # SDK performs discovery + the same page once more; the probe fetched it once.
    import requests
    from akshare.stock_feature.stock_tfp_em import stock_tfp_em
    calls = []
    class Response:
        def json(self): return deepcopy(payload)
    def replay(url, params):
        calls.append((url, dict(params))); return Response()
    with patch('requests.get', side_effect=replay):
        frame = stock_tfp_em(date=probe['day'].replace('-', ''))
    assert len(calls) == 2
    assert calls[0] == (probe['url'], probe['params'])
    assert calls[1] == (probe['url'], dict(probe['params'], pageNumber=1))
    expected_url = requests.Request('GET', probe['url'], params=probe['params']).prepare().url
    assert all(requests.Request('GET', url, params=params).prepare().url == expected_url for url, params in calls)
    assert frame['代码'].tolist() == [r['SECURITY_CODE'] for r in rows]
    classified = read(spec['classification_output']); committed(spec['classification_output'])
    by_code = {r['SECURITY_CODE']:r for r in rows}
    assert [r['symbol'] for r in classified] == spec['symbols']
    expected = ['UNKNOWN_END_NOT_ASSUMED_ACTIVE', 'RECORDED_FULL_DAY_INTERVAL', 'RECORDED_FULL_DAY_INTERVAL']
    assert [r['state'] for r in classified] == expected
    for row in classified:
        assert row['raw_record'] == by_code[row['symbol'][2:]] and row['historical_pit_certified'] is False
        assert row['predicted_resumption_used'] is row['absence_proves_trading'] is False
        if row['state'] == 'RECORDED_FULL_DAY_INTERVAL':
            assert row['recorded_start'] <= probe['day'] + ' 09:30:00' and row['recorded_end'] >= probe['day'] + ' 15:00:00'
    future = [r['SECURITY_CODE'] for r in rows if r['SUSPEND_START_TIME'] > probe['day'] + ' 15:00:00']
    assert future == ['600567']
    tests = read(spec['test_output']); committed(spec['test_output'])
    assert tests['tests_run'] == 7 and tests['errors'] == tests['failures'] == 0
    http_requests += packet['actual_http_requests']; assert http_requests == 12
    report = dict(status='PASS_V123A_PRIMARY_STATUS_SOURCES_AND_INTRADAY_SNAPSHOT_BOUNDARIES',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
        complete_directories=6, raw_directory_rows=directory_rows, original_pdfs=5, original_pages=pages,
        primary_quote_references=sum(len(r['primary_refs']) for r in review['records']),
        inherited_files_rehashed=len(preserved), unrelated_swift_unchanged=True,
        source_query_future_starts=future, query_date_is_not_pit_certificate=True,
        sdk_request_equivalence_verified=True, sdk_equivalence_basis='EXACT_PREPARED_GET_URL',
        sdk_offline_page_reads=2, tests_passed=7,
        preserved_failure=spec['preserved_failure'],
        classified_source_intervals={r['symbol']:r['state'] for r in classified},
        prior_live_requests=12, new_audit_http_requests=0, old_signals_or_trades_changed=False,
        new_model_fits=0, new_account_replays=0, new_signals=0, qualified_win_rate=None,
        automatic_signal_universe_exclusion_enabled=False,
        output_sha256={p:sha(p) for p in [spec['primary_review'], spec['classification_output'], spec['test_output']]})
    output = ROOT / spec['audit_output']
    with output.open('x') as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Source audit is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
