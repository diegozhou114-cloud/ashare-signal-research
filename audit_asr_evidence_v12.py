"""Independent receipt/freeze/entitlement-interval and exchange-cash audit."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re
import subprocess

import pandas as pd

from asr_collect_evidence_v12 import DATA, PUB, SPEC, checked_spec
from asr_evidence_v12 import verify_reviewed_dates
from asr_reference_ingest import ROOT, dump, sha
from cash_settlement import money
from settlement_bridge_v9 import require_model_qualification


def audit_exit_sources(receipts):
    """Rebuild complete query results from byte receipts, not directory counts."""
    searches = json.loads((DATA/'neeq_complete_discovery.json').read_text())
    required = set(json.loads(SPEC.read_text())['overdue_symbols'])-{'sh600270'}
    if {s['symbol'] for s in searches} != required or len(searches) != len(required):
        raise ValueError('Missing registered delisted-board issuer')
    pages_checked = 0
    for search in searches:
        if not search['ok']:
            raise ValueError('Incomplete NEEQ discovery')
        pages = []
        for receipt in receipts:
            q = receipt['query'].get('data', {})
            if (receipt['ok'] and receipt['url'].endswith('/infoResult_en.do') and
                    q.get('flag') == '1' and q.get('companyCd') == search['code'] and
                    q.get('startTime') == search['start'] and q.get('endTime') == search['end'] and
                    q.get('keyword') == '' and q.get('isNewThree') == '0' and
                    receipt['query'].get('params') == {'callback': 'asr'}):
                raw = (DATA/'http'/receipt['file']).read_text().strip()
                if not raw.startswith('asr(') or not raw.endswith(')'):
                    raise ValueError('Invalid NEEQ JSONP receipt')
                page = json.loads(raw[4:-1])[0]['listInfo']
                if page['number'] != int(q['page']) or page['size'] != 20:
                    raise ValueError('NEEQ page identity mismatch')
                pages.append((page, receipt['sha256']))
        pages.sort(key=lambda pair: pair[0]['number'])
        total = len(search['rows'])
        if (not pages or [p['number'] for p, _ in pages] != list(range(pages[0][0]['totalPages'])) or
                total != pages[0][0]['totalElements']):
            raise ValueError('Incomplete NEEQ pagination')
        rebuilt = []
        for i, (page, digest) in enumerate(pages):
            if (page['totalElements'] != total or page['totalPages'] != len(pages) or
                    page['firstPage'] != (i == 0) or page['lastPage'] != (i == len(pages)-1) or
                    page['numberOfElements'] != len(page['content'])):
                raise ValueError('NEEQ totals/page clocks changed')
            for row in page['content']:
                if row['companyCd'] != search['code'] or not search['start'] <= row['publishDate'] <= search['end']:
                    raise ValueError('NEEQ wrong issuer/date')
                rebuilt.append(dict(row, receipt_sha256=digest))
        rebuilt.sort(key=lambda r: (r['publishDate'], r['destFilePath']))
        if rebuilt != search['rows'] or len({r['destFilePath'] for r in rebuilt}) != total:
            raise ValueError('NEEQ rows changed or duplicated')
        pages_checked += len(pages)
    documents = json.loads((DATA/'exit_documents.json').read_text())
    from pypdf import PdfReader
    for doc in documents:
        if not doc['download_ok'] or sha(ROOT/doc['file']) != doc['sha256'] or sha(ROOT/doc['text_file']) != doc['text_sha256']:
            raise ValueError('Exit PDF receipt changed')
        if not any(r['ok'] and r['url'] == doc['url'] and r.get('sha256') == doc['sha256'] for r in receipts):
            raise ValueError('Exit PDF has no HTTP receipt')
        search = next(s for s in searches if s['symbol'] == doc['symbol'] and s['code'] == doc['code'])
        if not any(doc['url'].endswith(r['destFilePath']) and doc['published_date'] == r['publishDate']
                   and doc['title'] == r['disclosureTitle'] for r in search['rows']):
            raise ValueError('Exit PDF absent from complete issuer query')
    review = json.loads((ROOT/'research/asr_v12_reviewed_exits.json').read_text())
    if {c['symbol'] for c in review['cases']} != {s['symbol'] for s in searches} or len(review['cases']) != len(searches):
        raise ValueError('Exit evidence issuer coverage differs')
    for doc in review['documents']:
        if not any(d['sha256'] == doc['sha256'] and d['url'] == doc['url'] for d in documents):
            raise ValueError('Unknown reviewed exit PDF')
        pages = [re.sub(r'\s+', '', p.extract_text() or '') for p in PdfReader(ROOT/doc['file']).pages]
        for visual in doc['visual_review']:
            if sha(ROOT/visual['file']) != visual['sha256']:
                raise ValueError('Exit visual page changed')
        if {v['page'] for v in doc['visual_review']} != set(doc['reviewed_pages']):
            raise ValueError('Exit reviewed pages differ')
        if doc['quote_machine_verified']:
            if doc['verification_method'] != 'extracted_text_and_visual':
                raise ValueError('Invalid exit text verification claim')
            for proof in doc['proofs']:
                if re.sub(r'\s+', '', proof['quote']) not in pages[proof['page']-1]:
                    raise ValueError('Exit PDF text quotation mismatch')
        elif doc['verification_method'] != 'visual_scan_transcription':
            raise ValueError('Manual scan review must remain explicit')
        if any(p['page'] not in doc['reviewed_pages'] for p in doc['proofs']):
            raise ValueError('Quotation page not visually reviewed')
    for case in review['cases']:
        doc = next(d for d in review['documents'] if d['sha256'] == case['source_sha256'])
        quotes = ''.join(re.sub(r'\s+', '', p['quote']) for p in doc['proofs'])
        start, deadline = pd.to_datetime([case['announced_transfer_start_date'], case['announced_early_confirmation_deadline']])
        if (doc['symbol'] != case['symbol'] or doc['code'] != case['successor_code'] or
                not doc['published_date'] <= str(start.date()) <= review['evidence_cutoff'] or deadline > start or
                f'{start.year}年{start.month}月{start.day}日' not in quotes or
                f'{deadline.year}年{deadline.month}月{deadline.day}日' not in quotes):
            raise ValueError('Exit case differs from reviewed date/issuer evidence')
        if (case['automatic_close_allowed'] or case['account_receipt_verified'] or
                any(case[k] is not None for k in ['account_confirmation_date', 'actual_physical_quantity',
                    'actual_sale_date', 'actual_recovery_cny'])):
            raise ValueError('Public announcement cannot settle an account')
    correction = review['correction']
    corrected = next(c for c in review['cases'] if c['symbol'] == correction['symbol'])
    if corrected['announced_early_confirmation_deadline'] != correction['corrected_early_confirmation_deadline']:
        raise ValueError('Superseded confirmation deadline used')
    for source, target in [(DATA/'neeq_complete_discovery.json', PUB/'neeq_discovery.json'),
                           (DATA/'exit_documents.json', PUB/'downloaded_exit_documents.json')]:
        target.write_bytes(source.read_bytes())
    return dict(securities=len(searches), directory_rows=sum(len(s['rows']) for s in searches),
        query_pages=pages_checked, downloaded_exit_documents=len(documents), reviewed_exit_documents=len(review['documents']),
        machine_text_verified_documents=sum(d['quote_machine_verified'] for d in review['documents']),
        visual_scan_transcription_documents=sum(not d['quote_machine_verified'] for d in review['documents']),
        actual_account_recoveries_verified=0, original_overdue_batches_closed=0)


def audit():
    spec = checked_spec()
    recorded = subprocess.check_output(['git', 'show', 'c18d802:research/asr_v12_evidence.json'], cwd=ROOT)
    if recorded != SPEC.read_bytes():
        raise ValueError('Preregistration changed after source observation')
    preserved = dict(spec['frozen_sha256'])
    account_outputs = {}
    for phase, base in [('v8', ROOT/'data_research/asr_v8/results'), ('v11', ROOT/'data_research/asr_v11')]:
        summary = json.loads((ROOT/f'reports_v3/asr_{phase}/summary.json').read_text())
        for name, digest in summary['all_output_sha256'].items():
            preserved[str((base/name).relative_to(ROOT))] = digest
        account_outputs[phase] = len(summary['all_output_sha256'])
    previous = json.loads((ROOT/'reports_v3/asr_v8/summary.json').read_text())
    preserved['models_v3/bundle.joblib'] = previous['frozen_model_sha256']
    for fold in previous['model_folds']:
        preserved[fold['file']] = fold['sha256']
    v10 = json.loads((ROOT/'reports_v3/asr_v10/summary.json').read_text())
    preserved.update(v10['evidence_sha256'])
    for name, digest in preserved.items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed frozen asset: '+name)
    receipts = json.loads((DATA/'http/manifest.json').read_text())
    if len(receipts) > spec['collection']['maximum_requests']:
        raise ValueError('HTTP budget exceeded')
    for r in receipts:
        if 'file' in r and sha(DATA/'http'/r['file']) != r['sha256']:
            raise ValueError('Changed raw HTTP receipt')
    if len(list((DATA/'http').glob('*.pdf'))) > spec['collection']['max_documents']:
        raise ValueError('PDF budget exceeded')
    exits = audit_exit_sources(receipts)
    sources = json.loads((DATA/'action_candidates.json').read_text())
    if [r['symbol'] for r in sources] != spec['action_symbols']:
        raise ValueError('Missing preregistered source request')
    for item in sources:
        if not item['ok']:
            continue
        receipt = next(r for r in receipts if r.get('sha256') == item['receipt_sha256'] and
                       r['url'] == spec['collection']['action_endpoint'] and
                       r['query'] == {'params': {'scode': item['symbol'][2:]}})
        if json.loads((DATA/'http'/receipt['file']).read_text())['records'] != item['source_rows']:
            raise ValueError('Candidate source rows changed')
    review = json.loads((ROOT/'research/asr_v12_reviewed_record_dates.json').read_text())['events']
    verify_reviewed_dates(review)
    supplemental = json.loads((PUB/'action_supplement.json').read_text())
    for name, digest in {**supplemental['input_sha256'], **supplemental['output_sha256']}.items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed v12 action evidence')
    catalog = pd.read_csv(DATA/'supplemented_event_catalog.csv')
    exposed = pd.read_csv(DATA/'holding_event_exposures.csv')
    expected = set()
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    for account in v11['runs']:
        batches = pd.read_csv(ROOT/'data_research/asr_v11'/(account['id']+'__batches.csv'))
        by_symbol = {s: list(rows.itertuples()) for s, rows in batches.groupby('symbol')}
        for event in catalog.itertuples():
            if event.symbol not in by_symbol:
                continue
            for b in by_symbol[event.symbol]:
                end = b.exit_date if pd.notna(b.exit_date) else '9999-12-31'
                if pd.notna(event.record_date):
                    held = b.entry_date <= event.record_date < end and event.record_date <= spec['evidence_cutoff']
                else:
                    held = b.entry_date < event.ex_date <= end and event.ex_date <= spec['evidence_cutoff']
                if held:
                    expected.add((account['id'], int(b.batch_id), event.symbol, event.ex_date))
    actual = set(zip(exposed.account, exposed.batch_id, exposed.symbol, exposed.ex_date))
    if expected != actual or len(actual) != len(exposed):
        raise ValueError('Entitlement intervals do not reconcile across all 12 accounts')
    unique = pd.read_csv(PUB/'event_priority.csv')
    if set(zip(unique.symbol, unique.ex_date)) != {(s, d) for _, _, s, d in expected}:
        raise ValueError('Unique event queue differs')
    for event in review:
        row = catalog[catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])].iloc[0]
        if row.record_date != event['record_date'] or not row.record_date_primary_verified_v12:
            raise ValueError('Reviewed record date lost')
    exchange = json.loads((PUB/'share_exchange_fixtures.json').read_text())
    for name, digest in exchange['input_sha256'].items():
        if sha(ROOT/name) != digest:
            raise ValueError('Exchange raw bar changed')
    for f in exchange['fixtures']:
        if Decimal(f['old_quantity'])*Decimal('3.8225') != f['new_quantity']:
            raise ValueError('Incorrect exchange quantity')
        if money(Decimal('200000')+sum(Decimal(r['cash_delta']) for r in f['receipts'])) != Decimal(f['final_snapshot']['cash']):
            raise ValueError('Exchange cash does not reconcile')
        conversions = [r for r in f['receipts'] if r['kind'] == 'share_exchange_fixture']
        sells = [r for r in f['receipts'] if r['kind'] == 'sell']
        if len(conversions) != 1 or Decimal(conversions[0]['cash_delta']) != 0:
            raise ValueError('Exchange cannot manufacture cash')
        if sells[0]['date'] != '2019-01-18' or sells[0]['quantity'] != f['new_quantity']:
            raise ValueError('Invalid successor sale clock/quantity')
        buys = [r for r in f['receipts'] if r['kind'] == 'buy']
        if (len(buys) != 1 or len(sells) != 1 or buys[0]['date'] != '2018-12-12' or
                buys[0]['quantity'] != f['old_quantity'] or buys[0]['symbol'] != 'sh600270' or
                sells[0]['symbol'] != 'sh601598' or
                any(Decimal(q) != 0 for q in f['final_snapshot']['physical_shares'].values()) or
                any(Decimal(q) != 0 for q in f['final_snapshot']['tax_shares'].values())):
            raise ValueError('Invalid fixed exchange entry/exit')
        expected_cash = Decimal('200000')
        for trade, raw, sign in [(buys[0], Decimal('20.66'), -1), (sells[0], Decimal('5.3'), 1)]:
            price = raw*(1-Decimal(sign)*Decimal(f['slippage_bps'])/10000)
            notional = money(Decimal(trade['quantity'])*price)
            fees = money(max(Decimal('5'), notional*Decimal('.0003')))+money(notional*Decimal('.00002'))
            if sign == 1:
                fees += money(notional*Decimal('.001'))
            delta = Decimal(sign)*notional-fees
            if Decimal(trade['price']) != price or Decimal(trade['fees']) != fees or Decimal(trade['cash_delta']) != delta:
                raise ValueError('Exchange raw-price/slippage/fee arithmetic mismatch')
            expected_cash += delta
        if expected_cash != Decimal(f['final_snapshot']['cash']) or money(expected_cash-200000) != Decimal(f['scenario_pnl_cny']):
            raise ValueError('Exchange cash not independently reconciled')
    evidence = dict(complete_event_coverage=False, strict_pit=False, exit_risk_coverage=False,
                    all_action_types_supported=False, historical_fees_verified=False)
    try:
        require_model_qualification(evidence)
    except ValueError as exc:
        blocking = str(exc)
    else:
        raise AssertionError('Incomplete evidence qualified the model')
    tests = json.loads((PUB/'test_results.json').read_text())
    if not tests['passed'] or not tests['model_unchanged']:
        raise ValueError('Release regression not passed')
    dump(PUB/'http_manifest.json', receipts)
    result = dict(name='asr', status='PASS_EVIDENCE_SLICE_FULL_MODEL_STILL_BLOCKED',
        audited_at=datetime.now(timezone.utc).isoformat(), preregistration_commit='c18d802',
        spec_sha256=sha(SPEC), frozen_assets_preserved=len(preserved), old_output_counts=account_outputs,
        frozen_historical_weights=len(previous['model_folds']), production_bundle_unchanged=True,
        http_attempts=len(receipts), http_failures=sum(not r['ok'] for r in receipts),
        downloaded_pdf_versions=len(list((DATA/'http').glob('*.pdf'))),
        reviewed_record_date_documents=len(review), new_record_date_quotes=sum(len(e['proofs']) for e in review),
        exit_evidence=exits,
        audited_holding_exposure_rows=len(actual), observed_events=len(unique),
        missing_record_dates=int(unique.record_date.isna().sum()), exchange_accounting_fixtures=len(exchange['fixtures']),
        regression_tests=tests['tests_run'], qualified_win_rate=None, full_model_block_reason=blocking,
        live_trading_approved=False, model_retrained=False, new_market_backtest=False,
        jev_review='UNAVAILABLE_NO_MCP_TOOL',
        source_sha256={name: sha(ROOT/name) for name in ['asr_collect_evidence_v12.py', 'asr_evidence_v12.py',
            'share_exchange_v12.py', 'audit_asr_evidence_v12.py', 'test_evidence_v12.py', 'test_evidence_release_v12.py']},
        evidence_sha256={str(p.relative_to(ROOT)): sha(p) for p in [PUB/'action_supplement.json',
            PUB/'share_exchange_fixtures.json', PUB/'test_results.json', PUB/'http_manifest.json',
            PUB/'neeq_discovery.json', PUB/'downloaded_exit_documents.json',
            ROOT/'research/asr_v12_reviewed_record_dates.json', ROOT/'research/asr_v12_reviewed_exits.json']})
    dump(PUB/'evidence_audit.json', result)
    print(json.dumps({k: v for k, v in result.items() if not k.endswith('sha256')}, ensure_ascii=False, indent=2))
    return result


if __name__ == '__main__':
    audit()
