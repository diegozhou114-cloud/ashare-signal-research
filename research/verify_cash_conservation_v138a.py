"""Independent source-only proof of bounded same-event joint zeros and cash terms."""
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd
import pymupdf as fitz
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('actual_cash_credit_verified', 'actual_tax_debit_verified',
    'individual_fractional_allocation_verified', 'new_share_tax_age_verified',
    'full_PIT_certified', 'original_signal_pit_available', 'tax_conflict', 'literal_zero_components',
    'share_credit_clock_applicable', 'new_share_trading_clock_applicable')


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def compact(text): return re.sub(r'\s', '', text)


def screen(texts, ident):
    # Defined independently of the recorder/registration implementation.
    post = re.findall(r'本次权益分派(?:实施)?后，公司(?:总股本(?:和股本结构)?|股本情况)不发生变动。', texts[ident])
    excluded = sorted(set(re.findall(r'注销|缩股|减资|回购|合并|抵销|抵消|抵扣|对冲|增发|配股|送股|送红|转增|转赠', ''.join(texts.values()))))
    title = bool(re.search(r'(?:权益分派|利润分配).*?实施公告', texts[ident][:300]))
    return post, excluded, title, bool(post) and not excluded and title


def quote(binding, ident, pages):
    assert binding['announcement_id'] == ident
    fragments = binding['fragments']; assert fragments
    assert len({q['page'] for q in fragments}) == len(fragments)
    parts = []
    for q in fragments:
        assert all(type(q[k]) is int for k in ('page', 'start', 'end'))
        assert 1 <= q['page'] <= len(pages)
        t = pages[q['page'] - 1]
        assert 0 <= q['start'] < q['end'] <= len(t)
        assert t[q['start']:q['end']] == q['quote']
        parts.append(q['quote'])
    return compact(''.join(parts))


def check_event(e, target, document, pages):
    aid = document['announcement_id']
    assert all(e[k] == target[k] for k in ('symbol', 'record_date', 'ex_date'))
    assert e['event_id'] == 'v138_' + e['symbol'] + '_' + e['ex_date']
    assert e['announcement_id'] == aid and e['announcement_date'] == document['published_date']
    assert e['source_file'] == document['source_file'] and e['primary_sha256'] == document['source_sha256']
    assert e['market_scope'] == 'A_SHARE' and e['investor_scope'] == 'ORDINARY_UNRESTRICTED_INDIVIDUAL'
    assert all(e[k] is False for k in FALSE_FIELDS)
    assert e['primary_verified'] is e['retrospective_settlement_only'] is True
    assert e['complete_evidence_latest_publication'] == document['published_date'] <= e['record_date'] < e['ex_date']
    assert all(k not in e for k in ('credit_date', 'first_trading_date', 'literal_mixed_coefficients'))
    assert e['source_bindings'] == [dict(announcement_id=aid, page=n, start=0, end=len(t), quote=t)
        for n, t in enumerate(pages, 1)]
    assert e['symbol'][2:] in re.findall(r'(?:证券|股票)代码[:：](\d{6})', compact(pages[0]))
    values = {k:quote(v, aid, pages) for k, v in e['field_evidence'].items()}
    full = compact(''.join(pages))
    assert screen({aid:full}, aid)[3]
    assert values['post_distribution_capital_unchanged'] in screen({aid:full}, aid)[0]
    base = re.fullmatch(r'以公司现有总股本([0-9,]+)股为基数', values['base']); assert base
    base = int(base[1].replace(',', '')); assert base > 0
    assert e['derived_zero_components'] == dict(components=['bonus_per_share', 'transfer_per_share'],
        status='DERIVED_JOINT_ZERO_FROM_EXPLICIT_SAME_EVENT_POST_DISTRIBUTION_CAPITAL_UNCHANGED',
        literal_zero=False, scope='CLOSED_SAME_EVENT_DISTRIBUTION_NOT_ALL_CORPORATE_CAPITAL_CHANGES',
        nonnegative_distribution_components=True, total_issued_share_increment=0,
        offsetting_capital_change_terms_found=[], source_explicit_post_statement=True, before_capital=base,
        individual_allocation_certified=False, actual_account_settlement_certified=False)
    assert e['bonus_per_share'] == e['transfer_per_share'] == '0'
    patterns = dict(
        announced_net_cash_per_share=r'先按每10股派([0-9.]+)元',
        announced_short_supplement_per_old_share=r'持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元',
        announced_medium_supplement_per_old_share=r'持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元')
    gross = re.fullmatch(r'向全体股东每10股派(?:([0-9.]+)元人民币现金|人民币([0-9.]+)元现金)', values['cash_per_share'])
    assert gross and D(next(x for x in gross.groups() if x is not None)) / 10 == D(e['cash_per_share']) > 0
    for field, regex in patterns.items():
        m = re.fullmatch(regex, values[field]); assert m and D(m[1]) / 10 == D(e[field])
    scope = '持有非股改、非新股限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收'
    assert values['investor_scope'] == scope
    assert scope + '，' + values['announced_net_cash_per_share'] in full
    assert values['fifo'] == '根据先进先出的原则，以投资者证券账户为单位计算持股期限'
    legacy = e['record_date'] < '2015-09-08'; assert e['record_date'] != '2015-09-08'
    assert e['tax_regime'] == ('legacy' if legacy else 'modern')
    gross = D(e['cash_per_share'])
    for field, ratio in [('announced_net_cash_per_share', '.95' if legacy else '1'),
        ('announced_short_supplement_per_old_share', '.15' if legacy else '.20'),
        ('announced_medium_supplement_per_old_share', '.05' if legacy else '.10')]:
        assert D(e[field]) == gross * D(ratio)
    for field, prefix in dict(record_date=r'本次权益分派股权登记日为：',
        ex_date=r'除(?:权除)?息日为：',
        pay_date=r'(?:本)?公司此次委托中国结算深圳分公司代派的现金红利将于').items():
        suffix = r'通过股东托管证券公司（或其他托管机构）直接划入其资金账户' if field == 'pay_date' else ''
        m = re.fullmatch(prefix + r'(\d{4})年(\d+)月(\d+)日' + suffix, values[field]); assert m
        assert date(*map(int, m.groups())).isoformat() == e[field]
    assert e['pay_date'] == e['ex_date']


def check_bundle(bundle, inventory, docs, parsed):
    assert bundle['source_scope'] == 'ISSUER_TERMS_AND_DERIVED_JOINT_ZERO_ONLY'
    assert len(bundle['documents']) == len(bundle['accepted_events']) == 2
    assert len(bundle['readiness']) == len(inventory['targets']) == 80
    events = {e['announcement_id']:e for e in bundle['accepted_events']}
    assert set(events) == set(inventory['selected_documents']) == {'1201212512', '1201624384'}
    for row, t in zip(bundle['readiness'], inventory['targets'], strict=True):
        assert {k:row[k] for k in t} == t
        ready = t['selected_for_financial_review']
        assert row['complete_terms_verified'] is ready and row['actual_broker_reconciled'] is False
        assert row['source_review_status'] == ('DERIVED_JOINT_ZERO_CASH_PENDING_AUDIT' if ready else 'INHERITED_UNKNOWN_OUTSIDE_POST_CAPITAL_SCREEN')
        if ready: check_event(events[t['primary_announcement_id']], t, docs[t['primary_announcement_id']], parsed[t['primary_announcement_id']])


def run(protocol):
    audit = read(protocol); spec = read(audit['source_protocol'])
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in {**spec['frozen_sha256'], **audit['frozen_sha256']}.items(): assert sha(p) == h, p
    inventory, prior = read(spec['inventory']), read(spec['prior_facts'])
    assert read(spec['prior_audit'])['source_facts_sha256'] == sha(spec['prior_facts'])
    queue = pd.read_csv(ROOT / spec['queue']).fillna('')
    gaps = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date', 'symbol'])
    assert [(t['symbol'], t['record_date']) for t in inventory['targets']] == list(zip(gaps.symbol, gaps.date))
    docs = {}
    for p in spec['document_bundles']:
        for d in read(p)['documents']: docs[d['announcement_id']] = d
    parsed, actual_used, selected = {}, {}, []
    for t in inventory['targets']:
        old = prior['readiness'][t['prior_review_index']]
        assert (old['symbol'], old['record_date'], old['ex_date']) == (t['symbol'], t['record_date'], t['ex_date'])
        assert old['complete_terms_verified'] is False
        old = old.get('inherited_review', old)
        ids = old.get('announcement_ids') or [old['primary_announcement_id']]
        assert ids == t['announcement_ids'] and t['primary_announcement_id'] == old.get('primary_announcement_id', ids[0])
        texts = {}
        for aid in ids:
            d = docs[aid]; assert sha(d['source_file']) == d['source_sha256']
            if aid not in parsed: parsed[aid] = [p.extract_text() or '' for p in PdfReader(ROOT / d['source_file']).pages]
            texts[aid] = compact(''.join(parsed[aid])); actual_used[aid] = d
        post, excluded, title, ready = screen(texts, t['primary_announcement_id'])
        assert (post, excluded, title, ready) == (t['post_distribution_capital_statements'],
            t['excluded_capital_or_component_terms'], t['implementation_title_verified'], t['selected_for_financial_review'])
        if ready: selected.append(t['primary_announcement_id'])
    assert len(parsed) == 84 and list(actual_used.values()) == inventory['documents']
    assert selected == inventory['selected_documents']
    assert inventory['outside_screen_financial_completeness_certified'] is False
    bundle, receipt = read(audit['source_facts']), read(audit['financial_receipt'])
    assert bundle['protocol_sha256'] == sha(audit['source_protocol'])
    manifest = {p['document']['announcement_id']:p for p in read(spec['page_manifest'])['documents']}
    assert receipt['reviewed_documents'] == len(receipt['documents']) == 2
    assert receipt['reviewed_pages'] == 5 and receipt['reviewed_reading_sheets'] == 2
    assert receipt['inherited_visual_receipt_sha256'] == sha(spec['visual_receipt'])
    page_count = 0
    for d, reviewed, aid in zip(bundle['documents'], receipt['documents'], selected, strict=True):
        packet = manifest[aid]; meta = packet['document']
        assert {k:d[k] for k in meta} == meta and d['complete_financial_text_reviewed'] is True
        assert d['pages'] == packet['pages'] and reviewed['announcement_id'] == aid
        assert reviewed['pages'] == [dict(p, visually_reviewed=True) for p in packet['pages']]
        assert reviewed['reading_sheets'] == packet['reading_sheets']
        for binding in meta['metadata_bindings']:
            m = read(binding['file'])[binding['row']]
            assert m['symbol'] == d['symbol'] and str(m['announcement_id']) == aid
            assert m['published_date'] == d['published_date'] and (m.get('source_sha256') or m.get('sha256')) == d['source_sha256']
        with fitz.open(ROOT / d['source_file']) as pdf:
            for page, text, p in zip(pdf, parsed[aid], packet['pages'], strict=True):
                assert (ROOT / p['text_file']).read_bytes() == text.encode('utf-8')
                assert sha(p['text_file']) == p['text_sha256'] and sha(p['visual_file']) == p['visual_sha256']
                image, actual = fitz.Pixmap(str(ROOT / p['visual_file'])), page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                assert (image.width, image.height, image.n, image.samples) == (actual.width, actual.height, actual.n, actual.samples)
                page_count += 1
        for sheet in packet['reading_sheets']: assert sha(sheet['file']) == sheet['sha256']
    assert page_count == 5
    check = lambda b: check_bundle(b, inventory, docs, parsed)
    check(bundle); controls = []
    for n in range(2):
        for field, value in [('symbol', 'sz000000'), ('cash_per_share', '.1234567'), ('bonus_per_share', '.1'),
            ('transfer_per_share', '.1'), ('announced_net_cash_per_share', '.1234567'),
            ('announced_short_supplement_per_old_share', '.1234567'), ('announced_medium_supplement_per_old_share', '.1234567'),
            ('record_date', '2015-01-01'), ('ex_date', '2015-01-02'), ('pay_date', '2015-01-03'),
            ('announcement_id', '1204982636'), ('announcement_date', '2015-01-01'),
            ('tax_regime', 'modern' if n == 0 else 'legacy'), ('investor_scope', 'QFII'),
            ('retrospective_settlement_only', False), ('credit_date', '2015-01-03'),
            ('first_trading_date', '2015-01-03')]+[(k, True) for k in FALSE_FIELDS]:
            b = deepcopy(bundle); assert b['accepted_events'][n].get(field) != value
            b['accepted_events'][n][field] = value; controls.append((f'{n}_{field}', b))
        for field, value in [('literal_zero', True), ('total_issued_share_increment', 1),
            ('source_explicit_post_statement', False), ('offsetting_capital_change_terms_found', ['注销']),
            ('before_capital', 123), ('nonnegative_distribution_components', False)]:
            b = deepcopy(bundle); b['accepted_events'][n]['derived_zero_components'][field] = value
            controls.append((f'{n}_proof_{field}', b))
        for field, value in [('quote', '自分配方案披露至实施期间公司股本总额未发生变化。'), ('start', 0), ('page', 1)]:
            b = deepcopy(bundle); q = b['accepted_events'][n]['field_evidence']['post_distribution_capital_unchanged']['fragments'][0]
            assert q[field] != value; q[field] = value; controls.append((f'{n}_quote_{field}', b))
    b = deepcopy(bundle); b['readiness'][0]['complete_terms_verified'] = True; controls.append(('unknown_promoted', b))
    b = deepcopy(bundle); b['accepted_events'].append(deepcopy(b['accepted_events'][0])); controls.append(('duplicate_event', b))
    for name, b in controls:
        assert b != bundle
        try: check(b)
        except (AssertionError, KeyError, ValueError, TypeError): continue
        raise AssertionError('Negative control accepted: ' + name)
    # Predicate probes directly exercise the new admissibility boundary.
    head = '权益分派实施公告向全体股东每10股派0.5元人民币现金。'
    good = head + '本次权益分派后，公司总股本不发生变动。'
    assert screen({'x':good}, 'x')[3]
    probes = {'pre_implementation_only':head + '自分配方案披露至实施期间公司股本总额未发生变化。',
        'missing_event_scope':head + '公司总股本不发生变动。', 'no_post_statement':head}
    for term in ('注销', '缩股', '减资', '回购', '合并', '抵销', '抵消', '抵扣', '对冲', '增发', '配股', '送股', '送红', '转增', '转赠'):
        probes['offset_or_component_' + term] = good + term
    for name, text in probes.items():
        assert not screen({'x':text}, 'x')[3]; controls.append((name, None))
    result = dict(status='PASS_V138_ALL80_CENSUS_TWO_DERIVED_JOINT_ZERO_CASH_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol), auditor_sha256=sha(__file__),
        source_facts_sha256=sha(audit['source_facts']), financial_receipt_sha256=sha(audit['financial_receipt']),
        census_targets=80, associated_source_pdfs_reparsed=84, selected_source_documents=2,
        selected_pages_reparsed_and_pixels_rebuilt=5, accepted_events=bundle['accepted_events'],
        other_unknown_events_preserved=78, negative_controls_rejected=[n for n, b in controls],
        imports_producer_or_executor=False, socket_and_dns_disabled=True, issuer_terms_only=True,
        literal_zero_claimed=False, actual_broker_reconciled=False, new_http_requests=0,
        new_account_replays=0, new_model_fits=0, qualified_win_rate=None, model_promoted=False)
    with (ROOT / audit['output']).open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')
    print({k:v for k, v in result.items() if k not in ('accepted_events', 'negative_controls_rejected')}, 'controls', len(controls))


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Cash source audit must be offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
