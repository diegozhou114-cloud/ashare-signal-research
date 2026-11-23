"""Independent read-only receipt/selected-text audit and Decimal source diagnostics."""
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'research/asr_v84_issuer_terms.json'
PUB = ROOT / 'reports_v3/asr_v84/issuer_terms_20261118'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compact(value):
    return re.sub(r'\s+', '', value)


def run():
    spec = json.loads(SPEC.read_text())
    summary = json.loads((PUB / 'summary.json').read_text())
    terms = json.loads((PUB / 'reviewed_terms.json').read_text())
    assert sha(SPEC) == summary['spec_sha256']
    assert SPEC.read_bytes() == subprocess.check_output(
        ['git', 'show', summary['registration_commit'] + ':research/asr_v84_issuer_terms.json'], cwd=ROOT)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / path) == digest, path
    data = ROOT / spec['data_directory']
    directories = sorted((data / 'http').iterdir(), key=lambda p: int(p.name.split('_')[0]))
    assert len(directories) == len(summary['requests']) == summary['actual_http_requests'] == 8
    assert len(directories) <= spec['maximum_http_requests']
    queries, pdfs = {}, {}
    for i, directory in enumerate(directories):
        assert int(directory.name.split('_')[0]) == i + 1
        request = json.loads((directory / 'request.json').read_text())
        worker = json.loads((directory / 'worker_result.json').read_text())
        receipt = json.loads((directory / 'result.json').read_text())
        assert receipt == summary['requests'][i]
        assert receipt['ok'] and receipt['child_reaped'] and receipt['status'] == 200
        assert receipt['request_sha256'] == sha(directory / 'request.json')
        assert receipt['response_sha256'] == worker['response_sha256'] == sha(directory / 'response.bin')
        assert receipt['bytes'] == len((directory / 'response.bin').read_bytes())
        if request['method'] == 'POST':
            assert request['url'] == spec['announcement_endpoint']
            symbol = request['data']['stock'].split(',')[0]
            assert symbol not in queries
            queries[symbol] = (request, json.loads((directory / 'response.bin').read_bytes()))
        else:
            assert request['method'] == 'GET' and request['data'] is None
            assert request['url'].startswith('https://static.cninfo.com.cn/finalpage/')
            assert request['url'] not in pdfs
            pdfs[request['url']] = directory / 'response.bin'
    assert len(queries) == len(pdfs) == len(terms['cases']) == len(summary['cases']) == 4
    registered = {c['symbol']: c for c in spec['cases']}
    discovered = {c['symbol']: c for c in summary['cases']}
    docs = {d['symbol']: d for d in summary['documents']}
    assert len(docs) == 4
    secondary = {c['symbol']: c for c in json.loads((ROOT /
        'reports_v3/asr_v83/dividend_sources_20261118/dividend_source_audit.json').read_text())['facts']}
    trace_file = ROOT / 'reports_v3/asr_v82/factor_parity_20261117/upfrac_source_sensitivity.json'
    traces = {t['symbol']: t for t in json.loads(trace_file.read_text())['traces']}
    diagnostics = []
    for review in terms['cases']:
        symbol = review['symbol']
        case, discovery, doc = registered[symbol], discovered[symbol], docs[symbol]
        request, directory = queries[symbol[2:]]
        form = request['data']
        assert form['stock'] == symbol[2:] + ',' + case['org_id']
        assert form['column'] == ('szse' if symbol.startswith('sz') else 'sse')
        assert form['seDate'] == case['query_start'] + '~' + case['query_end']
        assert form['pageNum'] == '1' and form['searchkey'] == '实施'
        assert directory['totalAnnouncement'] == 1 and len(directory['announcements']) == 1
        row = directory['announcements'][0]
        day = datetime.fromtimestamp(row['announcementTime'] / 1000, timezone.utc).astimezone(
            ZoneInfo('Asia/Shanghai')).date().isoformat()
        assert row['secCode'] == symbol[2:] and case['query_start'] <= day <= case['query_end']
        assert discovery['complete'] and discovery['total'] == 1
        assert discovery['announcements'][0]['raw'] == row == doc['raw']
        assert str(row['announcementId']) == doc['announcement_id'] == review['announcement_id']
        assert doc['title'] == review['title'] == html.unescape(re.sub('<[^>]+>', '', row['announcementTitle']))
        assert doc['url'] == review['source_url'] == 'https://static.cninfo.com.cn/' + row['adjunctUrl']
        assert day == doc['published_date'] == review['directory_published_date']
        source = pdfs[doc['url']]
        assert source == ROOT / doc['file'] == ROOT / review['receipt_file']
        assert sha(source) == doc['sha256'] == review['source_pdf_sha256'] == sha(ROOT / review['source_pdf'])
        assert source.read_bytes() == (ROOT / review['source_pdf']).read_bytes()
        pages = [p.extract_text() or '' for p in PdfReader(source).pages]
        assert len(pages) == doc['pages'] == review['visual_review']['page_count'] == 4
        expected_text = '\n'.join('PAGE ' + str(i + 1) + '\n' + p for i, p in enumerate(pages))
        assert (ROOT / review['text_file']).read_text() == expected_text
        assert sha(ROOT / review['text_file']) == review['text_sha256'] == doc['text_sha256']
        for anchor in review['anchors']:
            assert compact(anchor['text']) in compact(pages[anchor['page'] - 1]), (symbol, anchor)
        for path, digest in review['visual_review']['render_sha256'].items():
            assert sha(ROOT / path) == digest, path
        assert review['visual_review']['all_pages_inspected']
        assert len(review['visual_review']['render_sha256']) == 5
        assert review['record_date'] == secondary[symbol]['record_date']
        assert review['ex_date'] == secondary[symbol]['target_date'] == case['target_date']
        assert Decimal(review['cash_per_eligible_share']) == Decimal(secondary[symbol]['provider_cash_cny_per_eligible_share'])
        assert review['bonus_ratio'] == review['transfer_ratio'] == '0'
        assert not review['account_receipt_verified'] and not review['account_settlement_ready']
        assert not review['primary_historical_PIT_certified']
        with localcontext() as context:
            context.prec = 50
            D = lambda value: Decimal(str(value))
            total, eligible = D(review['total_shares']), D(review['eligible_shares'])
            cash = D(review['cash_per_eligible_share'])
            if review['excluded_repurchase_shares'] is not None:
                assert total - D(review['excluded_repurchase_shares']) == eligible
            if review['cash_total'] is not None:
                assert eligible * cash == D(review['cash_total'])
            trace = traces[symbol]['tail20']
            position = next(i for i, r in enumerate(trace) if r['date'] == case['target_date'])
            assert position > 0
            before, after = trace[position - 1], trace[position]
            previous_close, current_close = D(before['raw_close']), D(after['raw_close'])
            implied = {name: previous_close * (1 - D(before[key]) / D(after[key]))
                       for name, key in [('sina', 'adjust_factor'), ('baostock', 'independent_factor')]}
            explicit = review['explicit_reference_cash_per_total_share']
            diagnostic = dict(symbol=symbol, ex_date=case['target_date'],
                previous_raw_close=str(previous_close), current_raw_close=str(current_close),
                cash_per_eligible_share=str(cash), explicit_reference_cash_per_total_share=explicit,
                unrounded_eligible_cash_spread_over_total_shares=str(eligible * cash / total),
                implied_factor_cash={k: str(v) for k, v in implied.items()},
                implied_cash_minus_eligible_cash={k: str(v - cash) for k, v in implied.items()},
                implied_cash_minus_explicit_reference_cash=None if explicit is None else {
                    k: str(v - D(explicit)) for k, v in implied.items()},
                reference_price_relative_close_return=None if explicit is None else str(
                    current_close / (previous_close - D(explicit)) - 1),
                hypothetical_gross_cash_holder_one_period_return=str((current_close + cash) / previous_close - 1),
                interpretation='Post-run numerical source diagnostic; hypothetical gross holder return is not actual account PnL. No source precision assumption, tolerance selection or performance test.')
            diagnostics.append(diagnostic)
    result = dict(status='PASS_PRIMARY_RECEIPTS_SELECTED_TERMS_AND_FACTOR_CASH_DIAGNOSTIC',
        verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha(Path(__file__)),
        summary_sha256=sha(PUB / 'summary.json'), selected_terms_sha256=sha(PUB / 'reviewed_terms.json'),
        trace_sha256=sha(trace_file), actual_http_requests=8, complete_directories=4,
        primary_pdf_documents=4, selected_term_reviews=4, rendered_pages=16,
        visual_review_attestation_and_hashes_verified=True,
        diagnostics=diagnostics, diagnostic_cases_selected_after_run=True,
        global_corporate_action_completeness_certified=False, historical_PIT_certified=False,
        account_settlement_ready=False, factor_replacement_qualified=False,
        model_changed=False, qualified_win_rate=None)
    with (PUB / 'issuer_terms_audit.json').open('x') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print(result['status'], '4 notices, 16 pages, 8 HTTP; model unchanged')


if __name__ == '__main__':
    run()
