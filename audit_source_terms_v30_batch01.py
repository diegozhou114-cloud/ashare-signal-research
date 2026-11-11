"""Reconstruct issuer facts from PDF text and pixels after the result freeze.

No transcription, production semantic validator or progress publisher is imported.
This is a separate code path run by the same agent, not an external review.
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback
import unicodedata

import pymupdf
from pypdf import PdfReader
sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
from PIL import Image

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v30/batch01'
FREEZE = '220821c'
D = Decimal
RATIOS = ['gross_cash_per_share', 'bonus_per_share', 'transfer_per_share']
CLOCKS = ['cash_pay_date_announced', 'share_credit_date_announced', 'first_trading_date_announced']


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT/path).read_text())


def norm(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def quote_text(quotes, documents):
    parts = []
    for q in quotes:
        d = documents[q['announcement_id']]; text = d['pages'][q['page']-1]['text']
        assert (q['source_file'], q['source_sha256']) == (d['source_file'], d['source_sha256'])
        assert 0 <= q['start'] < q['end'] <= len(text)
        assert text[q['start']:q['end']] == q['quote']
        parts.append(q['quote'])
    return norm(''.join(parts))


def cash_matches(text):
    return [(int(unit or 1), amount) for unit, amount in re.findall(r'每(10|1)?股派发现金(?:红利|股利)(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?\(含税\)', text)]


def source_ratios(doc):
    text = norm(''.join(p['text'] for p in doc['pages']))
    cash = {D(amount)/unit for unit, amount in cash_matches(text)}
    if not cash:
        m = re.search(r'扣税前每股现金红利为(\d+(?:\.\d+)?)元', text)
        assert m; cash = {D(m[1])}
    assert len(cash) == 1
    bonus = {D(amount)/int(unit or 1) for unit, amount in re.findall(r'每(10|1)?股(?:派送|送)红股(\d+(?:\.\d+)?)股', text)}
    transfer = {D(amount)/int(unit or 1) for unit, amount in re.findall(r'每(10|1)?股转增(\d+(?:\.\d+)?)股', text)}
    if '公司本次仅进行现金红利分配,无送股和转增分配' in text:
        bonus.add(D(0)); transfer.add(D(0))
    if '不进行资本公积金转增股本' in text:
        transfer.add(D(0))
    assert len(bonus) <= 1 and len(transfer) <= 1
    return dict(zip(RATIOS, [next(iter(cash)), next(iter(bonus), None), next(iter(transfer), None)]))


def chinese_date(value):
    m = re.fullmatch(r'(\d{4})年(\d+)月(\d+)日', value); assert m
    return date(*map(int, m.groups())).isoformat()


def source_clocks(doc, original):
    raw = unicodedata.normalize('NFKC', '\n'.join(p['text'] for p in doc['pages']))
    text = norm(raw)
    paid = {chinese_date(v) for v in re.findall(r'现金红利发放日(?:现金红利发放日)?[:：]?(\d{4}年\d+月\d+日)', text)}
    # Preserve whitespace between adjacent table cells before parsing numeric dates.
    day = r'(\d{4}/\d{1,2}/\d{1,2})'
    tables = re.findall(r'现金红利发放日\s*A股\s*'+day+r'\s*[-－]\s*'+day+r'\s+'+day, raw)
    for record, ex, pay in tables:
        parse = lambda s: date(*map(int, s.split('/'))).isoformat()
        assert (parse(record), parse(ex)) == (original['record_date'], original['ex_date'])
        paid.add(parse(pay))
    assert len(paid) == 1, ('cash clock source', original['index'], paid)
    listed = {chinese_date(v) for v in re.findall(r'新增无限售条件流通股份上市日[:：]?(\d{4}年\d+月\d+日)', text)}
    assert len(listed) <= 1
    # The two share events have generic direct-credit language but no dated credit.
    assert not re.search(r'\d{4}年\d+月\d+日直接记入股东', text)
    return dict(zip(CLOCKS, [next(iter(paid)), None, next(iter(listed), None)]))


def personal_section(text):
    starts = list(re.finditer(r'(?:对于|对)[^。;；]{0,65}?(?:自然人股东|个人股东)', text))
    if starts:
        text = text[starts[0].start():]
    else:
        marker = '个人从公开发行和转让市场取得的上市公司股票'
        assert marker in text; text = text[text.index(marker):]
    # Section numbers, rather than a QFII net amount, terminate the personal block.
    stop = re.search(r'(?:\([2345四五]\)[、,]?|[2345][、)])(?:对于|对持有|持有|对)|对于合格境外', text)
    return text[:stop.start()] if stop else text


def source_tax(text, gross):
    text = personal_section(text)
    temporary = re.search(r'暂不(?:扣缴|代扣代缴)(?:个人)?所得税', text)
    derived = False
    if temporary:
        initial = '0'
    elif re.search(r'(?:暂时按|先按|暂按|暂由公司按)5%', text):
        initial = '0.05'
    else:
        assert '暂按25%计入应纳税所得额' in text and '适用20%的税率' in text
        initial = str(D('0.25')*D('0.20')); derived = True
    table = '公司本次股息红利对应税款' in text
    if table:
        assert '全额计入20%0.32' in text and '50%计入10%0.16' in text
    else:
        effective = set(re.findall(r'实际税(?:负|率)为(?:股息红利所得的)?(\d+)%', text))
        assert {'20', '10'} <= effective
    exempt = '暂免征' in text
    if not exempt:
        assert re.search(r'超过1年.{0,45}实际税负为(?:股息红利所得的)?5%', text)
    rates = dict(one_month_inclusive='0.2', over_one_month_through_one_year_inclusive='0.1', over_one_year='0' if exempt else '0.05')
    amounts = re.findall(r'(?:每股(?:实际)?派发现金(?:红利|股利)?(?:为)?(?:人民币)?|(?:实际)?(?:派发|发放)现金红利(?:为)?每股(?:人民币)?)(\d+(?:\.\d+)?)元', text)
    amounts += re.findall(r'实际派发现金红利(\d+(?:\.\d+)?)元/股', text)
    initial_amounts = {a for a in amounts if D(a) == gross} if D(initial) == 0 else set(amounts)
    if D(initial) > 0:
        assert len(initial_amounts) == 1
    final = None
    if D(initial) == 0 and any(D(a) != gross for a in amounts):
        final = {k: gross*(1-D(r)) for k, r in rates.items()}
        assert set(final.values()) == {D(a) for a in amounts}
    return dict(initial=D(initial), derived_initial=derived, rates=rates, table=table, initial_amounts=initial_amounts, final=final)


def verify_semantics(event, original):
    for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id', 'documents']:
        assert event[k] == original[k], k
    documents = {d['announcement_id']: d for d in original['documents']}
    ident = event['implementation_source_id']; assert ident == original['source_id']
    doc = documents[ident]; assert doc['source_role'] == 'IMPLEMENTATION'
    text = norm(''.join(p['text'] for p in doc['pages']))
    expected_ratios = source_ratios(doc); expected_clocks = source_clocks(doc, original)
    for name, expected in (expected_ratios | expected_clocks).items():
        f = event['fields'][name]; actual = f['value']
        if expected is None:
            assert actual is None
        elif name in RATIOS:
            assert actual is not None and D(actual) == expected
        else:
            assert actual == expected
        if f['status'] == 'UNKNOWN':
            assert expected is None and f['evidence'] == []
            continue
        clause = quote_text(f['evidence'], documents)
        assert f['evidence'] and all(q['announcement_id'] == ident for q in f['evidence'])
        if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
            assert name in CLOCKS[1:] and expected is None
            assert expected_ratios['bonus_per_share'] == expected_ratios['transfer_per_share'] == 0
            assert clause == '公司本次仅进行现金红利分配,无送股和转增分配'
            continue
        assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and expected is not None
        assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
        if name in RATIOS:
            if expected == 0:
                assert f['method'] == 'EXPLICIT_NEGATIVE' and f['literal_amount'] == '0' and f['unit_shares'] == 1
                if name == 'bonus_per_share':
                    assert '无送股和转增分配' in clause
                else:
                    assert '无送股和转增分配' in clause or '不进行资本公积金转增股本' in clause
            elif name == 'gross_cash_per_share':
                values = cash_matches(clause)
                if not values:
                    m = re.fullmatch(r'扣税前每股现金红利为(\d+(?:\.\d+)?)元', clause); assert m
                    values = [(1, m[1])]; assert f['method'] == 'EXPLICIT_PRETAX_CASH_HEADING'
                else:
                    assert f['method'] == 'EXPLICIT_PER_UNIT'
                assert values == [(f['unit_shares'], f['literal_amount'])]
            else:
                label = '(?:派送|送)红股' if name == 'bonus_per_share' else '转增'
                m = re.search(r'每(10|1)?股'+label+r'(\d+(?:\.\d+)?)股', clause); assert m
                assert (int(m[1] or 1), m[2]) == (f['unit_shares'], f['literal_amount'])
        else:
            assert f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
            assert ('现金红利发放日' if name == CLOCKS[0] else '股份上市日') in clause
    tax = event['tax_terms']; expected_tax = source_tax(text, expected_ratios[RATIOS[0]])
    quoted_tax = quote_text(tax['evidence'], documents)
    assert all(q['announcement_id'] == ident for q in tax['evidence'])
    assert source_tax(quoted_tax, expected_ratios[RATIOS[0]]) == expected_tax
    assert tax['investor_scope'] == 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert D(tax['initial_withholding_rate']) == expected_tax['initial']
    assert tax['initial_withholding_basis'] == ('DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if expected_tax['derived_initial'] else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING')
    assert tax['final_rates'] == expected_tax['rates']
    assert tax['final_rates_basis'] == ('EXPLICIT_ANNOUNCED_TAX_TABLE' if expected_tax['table'] else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES')
    net = tax['initial_net_cash_per_share_announced']
    assert (net in expected_tax['initial_amounts']) if expected_tax['initial_amounts'] else net is None
    if expected_tax['final'] is None:
        assert tax['final_net_cash_per_share_announced'] is None
    else:
        assert {k: D(v) for k, v in tax['final_net_cash_per_share_announced'].items()} == expected_tax['final']
    assert tax['account_tax_deduction_verified'] is False
    assert tax['bonus_tax_basis_per_share'] is tax['supplement_per_share_announced'] is tax['supplement_per_share_derived'] is None
    assert tax['capital_transfer_tax_status'] == 'UNKNOWN' and tax['capital_transfer_tax_evidence'] == []
    assert event['visual_reviewed'] is True and event['review_notes'] and event['allocation_rounding_evidence'] == []
    complete = (all(v is not None for v in expected_ratios.values())
                and expected_ratios[RATIOS[1]] == expected_ratios[RATIOS[2]] == 0
                and event['fields'][CLOCKS[1]]['status'] == event['fields'][CLOCKS[2]]['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES')
    assert event['issuer_terms_complete'] is complete and event['primary_terms_reviewed'] is complete
    for k in ['actual_account_allocation_verified', 'actual_tax_payment_verified', 'books_posted', 'new_pnl_computed', 'full_strategy_replay_qualified']:
        assert event[k] is False
    expected_roles = []
    if any(d['source_role'] == 'SUPPLEMENTARY' and '发行' in d['title'] for d in documents.values()):
        expected_roles.append('ASSET_OR_FINANCING_ISSUE_PRICE_NOT_DISTRIBUTION')
    for marker, role in [('≈0.7682', 'VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND'), ('每股分配比例为32.13%', 'DISTRIBUTION_RATIO_NOT_BONUS_SHARES'),
                         ('分别为0.19元、0.18元、0.16元', 'UNASSIGNED_HEADLINE_NET_AMOUNTS_NOT_FINAL_PERSONAL_SCHEDULE'), ('公司本次股息红利对应税款', 'TAX_LIABILITY_NOT_CASH_DIVIDEND')]:
        if marker in text:
            expected_roles.append(role)
    assert [r['role'] for r in event['excluded_roles']] == expected_roles
    for r in event['excluded_roles']:
        clause = quote_text(r['evidence'], documents); assert all(v in clause for v in r['value'].split('/'))
        if r['role'].startswith('ASSET_OR_FINANCING'):
            assert all(documents[q['announcement_id']]['source_role'] == 'SUPPLEMENTARY' for q in r['evidence'])
    anomaly = '解禁前取得的股息红利暂减按10%计入应纳税所得额' in text
    assert bool(event['source_conflicts']) == anomaly
    for c in event['source_conflicts']:
        assert c['original_inclusion'] == '10%' and c['original_net'] == '0.09892'
        assert c['applicable_to_unrestricted_personal_tax'] is False
        assert '暂减按10%计入应纳税所得额' in quote_text(c['evidence'], documents)


def verify_progress(spec, review, actual, summary):
    previous = load(spec['prior_progress']); expected = deepcopy(previous)
    assert len(expected) == len(actual) == 216 and len({e['index'] for e in actual}) == 216
    by_index = {e['index']: e for e in review['events']}
    for row in expected:
        if row['index'] in by_index:
            e = by_index[row['index']]; assert row['review_state'] == 'UNREVIEWED'
            row.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
                       source_verified_ratios={k: e['fields'][k]['value'] for k in RATIOS}, source_review='reports_v3/asr_v30/batch01/source_review.json')
    assert actual == expected
    source_events = load(spec['event_file'])
    assert [[e[k] for k in ['index', 'symbol', 'ex_date']] for e in actual] == [[e[k] for k in ['index', 'symbol', 'ex_date']] for e in source_events]
    for row in actual:
        assert all(row[k] is False for k in ['settlement_pass', 'account_allocation_verified', 'books_posted'])
    states = dict(Counter(e['review_state'] for e in actual))
    assert states == summary['cumulative_review_states'] == {'PARTIAL_SOURCE_FIELDS': 56, 'ISSUER_TERMS_COMPLETE': 2, 'UNREVIEWED': 158}
    assert summary['cumulative_reviewed_events'] == sum(e['review_state'] != 'UNREVIEWED' for e in actual) == 58
    assert summary['cumulative_source_verified_ratio_fields'] == sum(v is not None for e in actual for v in e['source_verified_ratios'].values()) == 88
    assert summary['full_event_terms_remaining'] == 216-states['ISSUER_TERMS_COMPLETE'] == 214
    assert summary['registered178_reviewed'] == 20 and summary['registered178_remaining'] == 158
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases = load('reports_v3/asr_v25/cases.json'); assert len(cases) == 770
    selected = [c for c in cases if c['event_index'] in by_index]
    assert summary['batch_associations'] == len(selected) == 66
    assert summary['batch_associations_by_model'] == dict(Counter(c['model'] for c in selected))
    assert Counter(c['model'] for c in cases)['asr'] == summary['total_scope_asr_associations'] == 630
    complete = [c for c in selected if by_index[c['event_index']]['issuer_terms_complete']]
    assert len(complete) == summary['batch_issuer_complete_associations'] == 3
    assert summary['batch_issuer_complete_associations_by_model'] == dict(Counter(c['model'] for c in complete))
    assert summary['new_settlement_passes'] == summary['original_overdue_batches_closed'] == 0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert summary['new_pnl_computed'] is summary['model_retrained'] is summary['new_market_backtest'] is summary['win_rate_improvement_proven'] is False
    assert summary['independent_audit_status_at_freeze'] == 'PENDING_INDEPENDENT_AUDIT'
    for file, digest in summary['output_sha256'].items():
        assert sha(ROOT/file) == digest


def audit():
    spec = load('research/asr_v30_remaining_source_terms.json'); contract = load('research/asr_v30_batch01_result_contract.json')
    for commit, path in [('0b6d8e7', 'research/asr_v30_remaining_source_terms.json'), (FREEZE, 'research/asr_v30_batch01_result_contract.json')]:
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    for group in [spec['frozen_sha256'], contract['files_sha256']]:
        for file, digest in group.items():
            assert sha(ROOT/file) == digest, file
    for file in contract['files_sha256']:
        assert (ROOT/file).read_bytes() == subprocess.check_output(['git', 'show', FREEZE+':'+file], cwd=ROOT)
    pack = load('reports_v3/asr_v30/batch01/visual_pack.json'); review = load('reports_v3/asr_v30/batch01/source_review.json')
    sheets = load('reports_v3/asr_v30/batch01/reading_sheets.json'); summary = load('reports_v3/asr_v30/batch01/summary.json')
    batch = spec['batches'][0]; assert batch['batch_id'] == 'batch01'
    assert [e['index'] for e in pack] == [e['index'] for e in review['events']] == batch['event_indices']
    assert [e['index'] for e in load(spec['prior_progress']) if e['review_state'] == 'UNREVIEWED'] == spec['remaining_event_indices']
    assert [i for b in spec['batches'] for i in b['event_indices']] == spec['remaining_event_indices'] and len(spec['remaining_event_indices']) == 178
    source_events = {e['index']: e for e in load(spec['event_file'])}
    source_docs = {d['announcement_id']: d for d in load(spec['document_file'])}
    pages = 0
    for original, event in zip(pack, review['events']):
        e = source_events[original['index']]
        assert all(e[k] == original[k] for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id'])
        assert [d['announcement_id'] for d in original['documents']] == e['document_ids']
        flat = []
        for doc in original['documents']:
            source = source_docs[doc['announcement_id']]
            assert all(doc[k] == source[k] for k in ['title', 'source_role', 'source_file', 'source_sha256'])
            assert sha(ROOT/doc['source_file']) == doc['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(ROOT/doc['source_file']).pages]
            assert texts == load(source['text_file'])['pages'] == [p['text'] for p in doc['pages']]
            with pymupdf.open(ROOT/doc['source_file']) as pdf:
                assert len(pdf) == len(doc['pages'])
                for n, page in enumerate(doc['pages']):
                    assert page['page'] == n+1 and hashlib.sha256(texts[n].encode()).hexdigest() == page['text_sha256']
                    rendered = pdf[n].get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4), alpha=False).tobytes('png')
                    assert hashlib.sha256(rendered).hexdigest() == sha(ROOT/page['image_file']) == page['image_sha256']
                    flat.append({k: page[k] for k in ['page', 'image_file', 'image_sha256']} | dict(announcement_id=doc['announcement_id'])); pages += 1
        selected = [s for s in sheets if s['index'] == original['index']]
        assert event['reading_sheets'] == selected and [p for s in selected for p in s['pages']] == flat
        verify_semantics(event, original)
    for s in sheets:
        images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
        w, h = max(im.width for im in images), max(im.height for im in images)
        canvas = Image.new('RGB', (2*w, ((len(images)+1)//2)*h), '#bbbbbb')
        for n, im in enumerate(images):
            canvas.paste(im, ((n % 2)*w, (n//2)*h))
        buf = io.BytesIO(); canvas.save(buf, format='PNG')
        assert hashlib.sha256(buf.getvalue()).hexdigest() == sha(ROOT/s['image_file']) == s['image_sha256']
    assert len(pack) == summary['batch_events'] == 20 and pages == summary['batch_pages_visually_reviewed'] == 74
    assert len(sheets) == summary['batch_reading_sheets'] == 23
    assert sum(len(e['documents']) for e in pack) == summary['batch_documents'] == 23
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in RATIOS) == summary['batch_ratio_fields_verified'] == 26
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in CLOCKS) == summary['batch_clock_fields_verified'] == 22
    assert sum(e['issuer_terms_complete'] for e in review['events']) == summary['batch_issuer_complete_events'] == 1
    assert review['visual_pack_sha256'] == sha(PUB/'visual_pack.json') and review['reading_sheets_sha256'] == sha(PUB/'reading_sheets.json')
    assert review['network_requests'] == 0 and review['status'] == 'PAPER_ONLY_BLOCKED' and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec, review, load('reports_v3/asr_v30/batch01/term_review_progress.json'), summary)
    tests = load('reports_v3/asr_v30/batch01/test_results.json'); prior_tests = load('reports_v3/asr_v29/test_results.json')
    assert tests['modules'] == prior_tests['modules']+['test_source_terms_v30'] and tests['passed'] and tests['model_unchanged']
    assert tests['tests_run'] == summary['regression_tests'] == 600
    assert sha(ROOT/spec['coverage_file']) == summary['coverage_sha256'] == '90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib') == summary['model_bundle_sha256'] == 'a4da94dfb2471fee6c15a5373a7dc9edac56a9d67b4482b0b2c1567d868a9d37'
    return dict(status='PASS_BATCH01_SOURCE_TERMS_NOT_SETTLEMENT', audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True, external_reviewer=False, full216_progress_verified=True,
        source_registration_commit='0b6d8e7', source_result_freeze_commit='0dfbefa', complete_log_freeze_commit=FREEZE,
        frozen_old_files_verified=len(spec['frozen_sha256']), frozen_new_files_verified=len(contract['files_sha256']),
        events=20, documents=23, full_pages_reextracted_and_rerendered=pages, sheets_reassembled=len(sheets),
        batch_ratio_fields_verified=26, batch_clock_fields_verified=22, new_issuer_complete_events=1,
        cumulative_reviewed_events=58, cumulative_issuer_complete_events=2, cumulative_partial_events=56,
        cumulative_unreviewed_events=158, cumulative_ratio_fields_verified=88,
        full_event_terms_remaining=214, registered178_remaining=158, full178_review_complete=False,
        new_settlement_passes=0, new_pnl_computed=False, real_settlement_error_cny=None, qualified_win_rate=None,
        network_requests=0, coverage_unchanged=True, model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)), result_contract_sha256=sha(ROOT/'research/asr_v30_batch01_result_contract.json'))


if __name__ == '__main__':
    if (PUB/'evidence_audit.json').exists():
        raise ValueError('Do not overwrite an independent review receipt')
    try:
        value = audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(), audit_source_sha256=sha(Path(__file__))), f, ensure_ascii=False, indent=2); f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2); f.write('\n')
    print(value)
