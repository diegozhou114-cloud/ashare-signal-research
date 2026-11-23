"""Audit a negative document finding; no classifier, model or executor is run."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

import pymupdf
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v100_source_audit.json'
SELF = 'research/verify_unresolved_previous_sources_v100.py'


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def verify():
    for name in (SPEC, SELF):
        assert subprocess.check_output(['git', 'show', 'HEAD:' + name], cwd=ROOT) == (ROOT / name).read_bytes()
    spec = read(SPEC)
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    for name in spec['collection_protocols']:
        for p, h in read(name)['frozen_sha256'].items():
            assert sha(p) == h, p
    prior = read(spec['previous'])
    for key in ('artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256'):
        for p, h in prior[key].items():
            assert sha(p) == h, p

    catalog = read(spec['catalog'])
    raw = read(spec['raw_directory'])
    assert catalog['directory_complete'] and catalog['symbol'] == 'sh600228'
    assert catalog['exact_dates'] == ['2013-04-09']
    assert len(catalog['rows']) == catalog['total'] == raw['totalAnnouncement'] == len(raw['announcements']) == 15
    original = {r['announcementId']: r for r in raw['announcements']}
    assert len(original) == 15
    for row in catalog['rows']:
        item = original[row['announcement_id']]
        assert item['secCode'] == '600228' and item['orgId'] == 'gssh0600228'
        day = datetime.fromtimestamp(item['announcementTime'] / 1000, ZoneInfo('Asia/Shanghai')).date().isoformat()
        assert row['published_date'] == day
        assert row['url'] == 'https://static.cninfo.com.cn/' + item['adjunctUrl']
    collection = read(spec['catalog_receipt'])
    assert collection['http_requests'] == 1 and collection['error'] is None
    for p, h in collection['output_sha256'].items():
        assert sha(p) == h, p

    receipt = read(spec['documents_receipt'])
    assert receipt['attempted_http_requests'] == 2 and len(receipt['results']) == 2
    for row in receipt['results']:
        assert row['ok'] and row['attempts'] == 1 and row['response']['http_status'] == 200
        assert sha(row['response']['file']) == row['response']['sha256']
    renders = read(spec['render_manifest'])
    assert {(r['announcement_id'], r['page']) for r in renders} == {
        ('62341339', 1), ('62341339', 2), ('62320449', 1), ('62320449', 2)}
    assert len(renders) == 4
    documents = []
    for ident in ('62341339', '62320449'):
        pages = sorted((r for r in renders if r['announcement_id'] == ident), key=lambda r: r['page'])
        pdf = pages[0]['pdf']
        assert any(r['announcement_id'] == ident for r in catalog['rows'])
        reader, mu = PdfReader(ROOT / pdf), pymupdf.open(ROOT / pdf)
        assert len(reader.pages) == len(mu) == 2
        text = ''
        for row in pages:
            assert row['pdf'] == pdf and sha(pdf) == row['pdf_sha256']
            assert sha(row['image']) == row['image_sha256']
            index = row['page'] - 1
            independent = ''.join((reader.pages[index].extract_text() or '').split())
            page = mu[index]
            assert independent == ''.join(page.get_text().split())
            assert independent == ''.join((ROOT / spec['data_directory'] / f'{ident}_{index + 1}.txt').read_text().split())
            fresh = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
            old = pymupdf.Pixmap(ROOT / row['image'])
            assert (fresh.width, fresh.height, fresh.n, fresh.samples) == (old.width, old.height, old.n, old.samples)
            text += independent
        assert re.search('证券代码[：:]*600228', text[:200])
        assert '停牌' not in text and '复牌' not in text
        if ident == '62341339':
            assert '2013年4月3日、2013年4月8日' in text
        documents.append(dict(announcement_id=ident, pages=2, exact_target_open_state_proven=False))

    targets = [r for r in read(spec['parent_results']) if r['signal_date'] == '2013-03-29'
               and r['model'] in ('asr', 'asr_ranker_v58')]
    assert len(targets) == 6
    assert {(r['model'], r['slippage_bps']) for r in targets} == {
        (m, b) for m in ('asr', 'asr_ranker_v58') for b in (5, 10, 20)}
    for row in targets:
        assert row['net_return'] is row['net_pnl_cny'] is row['sleeve_positive'] is None
        assert any(u['symbol'] == 'sh600228' and u['date'] == '2013-04-10'
                   and u['reason'] == 'MISSING_PREVIOUS_SESSION' for u in row['unknown_execution_inputs'])
    result = dict(status='REVIEWED_DOCUMENTS_DO_NOT_PROVE_PREVIOUS_OPEN_STATE_SIX_NULL_CASES_RETAINED',
        verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha(SELF), protocol_sha256=sha(SPEC),
        documents=documents, pages_pixel_identical=4, raw_directory_rows_verified=15,
        new_collection_http_requests=3, audit_http_requests=0, source_absence_is_not_proof_of_trading_or_suspension=True,
        target_null_scenarios_retained=6, unchanged_parent_results_sha256=sha(spec['parent_results']),
        new_classifications=0, new_quotes=0, new_fills=0, new_account_replays=0, new_model_fits=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
        frozen_parent_artifacts_checked=len(prior['artifact_sha256']),
        frozen_parent_inputs_checked=len(prior['source_binding_input_sha256']),
        protected_sources_checked=len(prior['protected_code_sha256']))
    with (ROOT / spec['output']).open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    verify()
