"""Offline independent census, raw-PDF and modern issuer-term audit."""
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
    'full_PIT_certified', 'original_signal_pit_available', 'ledger_domain_implementation_verified', 'tax_conflict')


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def compact(text): return re.sub(r'\s', '', text)


def quotation(binding, ident, pages):
    assert binding['announcement_id'] == ident
    fragments = binding['fragments']; assert fragments
    assert len({q['page'] for q in fragments}) == len(fragments)
    assert [q['page'] for q in fragments] == sorted(q['page'] for q in fragments)
    parts = []
    for q in fragments:
        assert all(type(q[k]) is int for k in ('page', 'start', 'end'))
        assert 1 <= q['page'] <= len(pages)
        t = pages[q['page'] - 1]
        assert 0 <= q['start'] < q['end'] <= len(t)
        assert t[q['start']:q['end']] == q['quote']
        parts.append(q['quote'])
    return compact(''.join(parts))


def check_event(event, target, document, pages):
    ident = document['announcement_id']; e = event
    for k in ('symbol', 'record_date', 'ex_date'): assert e[k] == target[k]
    assert e['event_id'] == 'v136_' + e['symbol'] + '_' + e['ex_date']
    assert e['announcement_id'] == ident and e['announcement_date'] == document['published_date']
    assert e['source_file'] == document['source_file'] and e['primary_sha256'] == document['source_sha256']
    assert e['market_scope'] == 'A_SHARE' and e['investor_scope'] == 'ORDINARY_UNRESTRICTED_INDIVIDUAL'
    assert e['tax_regime'] == 'modern' and e['record_date'] >= '2015-09-08'
    assert e['primary_verified'] is e['retrospective_settlement_only'] is e['literal_mixed_coefficients'] is True
    assert all(e[k] is False for k in FALSE_FIELDS)
    assert e['complete_evidence_latest_publication'] == document['published_date'] <= e['record_date'] < e['ex_date']
    assert e['net_cash_basis'] == 'ORDINARY_INDIVIDUAL_TEMPORARILY_NO_WITHHOLDING_NOT_QFII_NET'
    assert e['source_bindings'] == [dict(announcement_id=ident, page=n, start=0, end=len(t), quote=t)
        for n, t in enumerate(pages, 1)]
    v = {k:quotation(b, ident, pages) for k, b in e['field_evidence'].items()}
    full = compact(''.join(pages))
    assert e['symbol'][2:] in re.findall(r'证券代码：(\d{6})', compact(pages[0]))
    assert v['bonus_per_share'] in ('送红股0股', '不送红股。')
    assert e['bonus_per_share'] == '0'
    assert v['unchanged_adoption'] == '本次实施的分配方案与股东大会审议通过的分配方案一致'
    assert e['literal_zero_components'] == dict(components=['bonus_per_share'], literal=True,
        basis='EXPLICIT_APPROVED_PLAN_ZERO_WITH_IDENTICAL_IMPLEMENTATION_IN_SAME_PDF')
    patterns = dict(cash_per_share=r'向全体股东每10股派([0-9.]+)元人民币现金',
        transfer_per_share=r'以资本公积金向全体股东每10股转增([0-9.]+)股',
        announced_short_supplement_per_old_share=r'持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元',
        announced_medium_supplement_per_old_share=r'持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元')
    for field, regex in patterns.items():
        match = re.fullmatch(regex, v[field]); assert match
        assert D(e[field]) == D(match[1]) / 10 and D(e[field]) > 0
    assert v['investor_and_initial_tax'] == '持有首发后限售股、股权激励限售股及无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税，待个人转让股票时'
    assert v['fifo'] == '根据先进先出的原则，以投资者证券账户为单位计算持股期限'
    assert v['long_exemption'] == '持股超过1年的，不需补缴税款'
    cash = D(e['cash_per_share'])
    assert D(e['announced_net_cash_per_share']) == cash
    assert D(e['announced_short_supplement_per_old_share']) == cash * D('.2')
    assert D(e['announced_medium_supplement_per_old_share']) == cash * D('.1')
    # Explicitly separate the other investor net shown just before the ordinary
    # individual's no-withholding clause from this ordinary-individual scope.
    other = re.search(r'每10股派([0-9.]+)元；' + re.escape(v['investor_and_initial_tax']), full)
    assert other and D(other[1]) / 10 == cash * D('.9')
    for field, pattern in dict(
        record_date=r'本次(?:分红派息|权益分派)股权登记日为：',
        ex_date=r'除权除息日为：',
        credit_date=r'本次(?:所送（转）股|所转增股份)于',
        first_trading_date=r'本次(?:所送（转）|所转)的无限售条件流通股的起始交易日为',
        pay_date=r'本公司此次委托中国结算深圳分公司代派的(?:股息|A股股东现金红利)将于').items():
        suffix = ('直接记入股东证券账户' if field == 'credit_date' else
            '通过股东托管证券公司（或其他托管机构）直接划入其资金账户' if field == 'pay_date' else '')
        m = re.fullmatch(pattern + r'(\d{4})年(\d+)月(\d+)日' + suffix, v[field]); assert m, field
        assert date(*map(int, m.groups())).isoformat() == e[field]
        if field not in ('record_date',): assert e[field] == e['ex_date']
    assert v['allocation'] == '若尾数相同时则在尾数相同者中由系统随机排序派发'
    base = re.fullmatch(r'本公司2017年年度(?:利润分配|权益分派)方案为：以公司现有总股本([0-9,]+)股为基数', v['base'])
    assert base
    table = e['aggregate_capital_table']; assert all(type(n) is int for n in table.values())
    assert table['before'] == int(base[1].replace(',', ''))
    m = re.fullmatch(r'三、总股本([0-9,]+)100\.00%?([0-9,]+)([0-9,]+)100\.00%?', v['table_total'])
    # Adjacent comma-separated integer columns have no extraction delimiter;
    # bind each published integer using its exact token including both ratios.
    expected = '三、总股本' + f"{table['before']:,}" + ('100.00' if ident == '1204982636' else '100.00%')
    expected += f"{table['added']:,}{table['after']:,}" + ('100.00' if ident == '1204982636' else '100.00%')
    assert m and v['table_total'] == expected
    assert table['before'] + table['added'] == table['after']
    residual = D(e['transfer_per_share']) * table['before'] - table['added']
    assert residual == (D('0') if ident == '1204982636' else D('.4'))
    # The issuer's aggregate .4-share residual is preserved, never assigned to
    # an individual or used to change the literal transfer ratio.
    assert e['individual_fractional_allocation_verified'] is False


def check_bundle(bundle, inventory, prior, docs, parsed):
    assert len(bundle['readiness']) == len(inventory['targets']) == 82
    assert bundle['scope'] == 'ISSUER_TERMS_ONLY_NO_NEW_LEDGER_OR_ACCOUNT_REPLAY'
    assert len(bundle['documents']) == len(bundle['accepted_events']) == 2
    events = {e['announcement_id']:e for e in bundle['accepted_events']}
    assert set(events) == set(inventory['selected_documents']) == {'1204982636', '1205033567'}
    assert len({e['event_id'] for e in bundle['accepted_events']}) == 2
    for r, t in zip(bundle['readiness'], inventory['targets'], strict=True):
        assert {k:r[k] for k in t} == t
        if t['review_origin'] == 'INHERIT_V128_UNKNOWN':
            assert r['review_status'] == 'INHERITED_UNKNOWN' and r['complete_terms_verified'] is False
            assert r['inherited_review'] == prior['readiness'][t['prior_review_index']]
            assert r['inherited_review']['complete_terms_verified'] is False
            continue
        ready = t['selected_for_complete_financial_review']
        assert r['complete_terms_verified'] is ready
        assert r['ledger_domain_implementation_verified'] is r['actual_broker_reconciled'] is False
        assert r['review_status'] == ('COMPLETE_ISSUER_SOURCE_ONLY_PENDING_AUDIT' if ready else 'OUTSIDE_LITERAL_ZERO_SCREEN_STILL_UNKNOWN')
        if ready: check_event(events[t['primary_announcement_id']], t, docs[t['primary_announcement_id']], parsed[t['primary_announcement_id']])


def run(protocol):
    audit = read(protocol); spec = read(audit['source_protocol'])
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, digest in {**spec['frozen_sha256'], **audit['frozen_sha256']}.items(): assert sha(p) == digest, p
    inventory, prior, dates, manifest = map(read, (spec['inventory'], spec['prior_source_facts'], spec['date_facts'], spec['page_manifest']))
    old_audit, date_audit = map(read, (spec['prior_source_audit'], spec['date_audit']))
    assert old_audit['source_facts_sha256'] == sha(spec['prior_source_facts'])
    assert date_audit['status'] == 'PASS_V134_326_GAPS_42_PDFS_131_PAGES_40_DATE_EVENTS'
    assert date_audit['source_facts_sha256'] == sha(spec['date_facts'])
    assert date_audit['visual_receipt_sha256'] == sha(spec['visual_receipt'])
    assert read(spec['visual_receipt'])['page_manifest_sha256'] == sha(spec['page_manifest'])
    queue = pd.read_csv(ROOT / spec['queue']).fillna('')
    gaps = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date', 'symbol'])
    assert [(t['symbol'], t['record_date']) for t in inventory['targets']] == list(zip(gaps.symbol, gaps.date))
    packets = {p['document']['announcement_id']:p for p in manifest['documents']}
    old = {(r['symbol'], r['record_date']):r for r in prior['readiness'] if not r['complete_terms_verified']}
    fresh = {(r['symbol'], r['record_date']):r for r in dates['events']}
    selected = []
    for t in inventory['targets']:
        k = t['symbol'], t['record_date']
        if k in old:
            assert t['review_origin'] == 'INHERIT_V128_UNKNOWN'
            assert prior['readiness'][t['prior_review_index']] == old[k]
            assert t['ex_date'] == old[k]['ex_date']; continue
        e = fresh[k]; ident = e['primary_announcement_id']
        assert t['primary_announcement_id'] == ident and t['ex_date'] == e['ex_date']
        text = compact(''.join((ROOT / p['text_file']).read_bytes().decode('utf-8') for p in packets[ident]['pages']))
        hits = re.findall(r'送红股0股|不送红股', text)
        yes = bool(hits) and '本次实施的分配方案与股东大会审议通过的分配方案一致' in text
        assert t['literal_zero_hits'] == hits and t['selected_for_complete_financial_review'] is yes
        if yes: selected.append(ident)
    assert len(old) == 42 and len(fresh) == 40 and selected == inventory['selected_documents']
    assert inventory['other38_financial_reviews_complete'] is inventory['other_source_domains_rejected'] is False
    bundle, receipt = map(read, (audit['source_facts'], audit['financial_receipt']))
    assert bundle['protocol_sha256'] == sha(audit['source_protocol'])
    docs, parsed, total = {}, {}, 0
    assert len(receipt['documents']) == receipt['reviewed_documents'] == 2
    assert receipt['reviewed_pages'] == 6 and receipt['reviewed_reading_sheets'] == 2
    assert receipt['inherited_visual_receipt_sha256'] == sha(spec['visual_receipt'])
    for d, reviewed, ident in zip(bundle['documents'], receipt['documents'], selected, strict=True):
        packet = packets[ident]; meta = packet['document']; docs[ident] = meta
        assert {k:d[k] for k in meta} == meta and d['pages'] == packet['pages']
        assert d['complete_financial_text_reviewed'] is True
        assert reviewed['announcement_id'] == ident and reviewed['reading_sheets'] == packet['reading_sheets']
        assert reviewed['pages'] == [dict(p, visually_reviewed=True) for p in packet['pages']]
        assert sha(d['source_file']) == d['source_sha256']
        pages = [p.extract_text() or '' for p in PdfReader(ROOT / d['source_file']).pages]
        parsed[ident] = pages
        for binding in d['metadata_bindings']:
            row = read(binding['file'])[binding['row']]
            assert row['symbol'] == d['symbol'] and str(row['announcement_id']) == ident
            assert row['published_date'] == d['published_date']
            assert (row.get('source_sha256') or row.get('sha256')) == d['source_sha256']
        with fitz.open(ROOT / d['source_file']) as pdf:
            assert len(pdf) == len(pages) == len(packet['pages'])
            for page, text, saved in zip(pdf, pages, packet['pages'], strict=True):
                assert (ROOT / saved['text_file']).read_bytes() == text.encode('utf-8')
                assert sha(saved['text_file']) == saved['text_sha256']
                assert sha(saved['visual_file']) == saved['visual_sha256']
                actual = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False)
                image = fitz.Pixmap(str(ROOT / saved['visual_file']))
                assert (actual.width, actual.height, actual.n, actual.samples) == (image.width, image.height, image.n, image.samples)
                total += 1
        for sheet in packet['reading_sheets']: assert sha(sheet['file']) == sheet['sha256']
    assert total == 6
    check = lambda value: check_bundle(value, inventory, prior, docs, parsed)
    check(bundle)
    controls = []
    for n in range(2):
        for field, value in [('symbol', 'sz000000'), ('cash_per_share', '.11'), ('bonus_per_share', '.01'),
            ('transfer_per_share', '.11'), ('announced_net_cash_per_share', '.01'),
            ('announced_short_supplement_per_old_share', '.1234567'), ('announced_medium_supplement_per_old_share', '.02'),
            ('record_date', '2018-01-01'), ('ex_date', '2018-01-02'), ('pay_date', '2018-01-03'),
            ('credit_date', '2018-01-04'), ('first_trading_date', '2018-01-05'),
            ('announcement_date', '2018-01-01'), ('announcement_id', '1208036376'),
            ('complete_evidence_latest_publication', '2018-01-01'), ('tax_regime', 'legacy'),
            ('investor_scope', 'QFII'), ('retrospective_settlement_only', False),
            ('literal_mixed_coefficients', False), ('market_scope', 'H_SHARE')]+[(k, True) for k in FALSE_FIELDS]:
            b = deepcopy(bundle); assert b['accepted_events'][n].get(field) != value
            if field in ('cash_per_share', 'bonus_per_share', 'transfer_per_share', 'announced_net_cash_per_share', 'announced_short_supplement_per_old_share', 'announced_medium_supplement_per_old_share'):
                assert D(b['accepted_events'][n][field]) != D(value), 'Control must change numeric value'
            b['accepted_events'][n][field] = value; controls.append((f'{n}_{field}', b))
        for ratio, name in [(D('.9'), 'foreign_net'), (D('.95'), 'legacy_net')]:
            b = deepcopy(bundle); e = b['accepted_events'][n]
            e['announced_net_cash_per_share'] = str(D(e['cash_per_share']) * ratio); controls.append((f'{n}_{name}', b))
        b = deepcopy(bundle); b['accepted_events'][n]['literal_zero_components']['literal'] = False
        controls.append((f'{n}_nonliteral_zero', b))
        b = deepcopy(bundle); del b['accepted_events'][n]['field_evidence']['bonus_per_share']
        controls.append((f'{n}_omitted_zero_proof', b))
        for field, value in [('quote', '伪造现金条款'), ('start', 0), ('page', 3)]:
            b = deepcopy(bundle); q = b['accepted_events'][n]['field_evidence']['cash_per_share']['fragments'][0]
            assert q[field] != value; q[field] = value; controls.append((f'{n}_quote_{field}', b))
        b = deepcopy(bundle); b['accepted_events'][n]['aggregate_capital_table']['added'] += 1
        controls.append((f'{n}_aggregate_rounding', b))
    b = deepcopy(bundle); b['readiness'][0]['complete_terms_verified'] = True; controls.append(('unknown_promoted', b))
    b = deepcopy(bundle); b['accepted_events'].append(deepcopy(b['accepted_events'][0])); controls.append(('duplicate', b))
    for name, b in controls:
        assert b != bundle
        try: check(b)
        except (AssertionError, KeyError, ValueError, TypeError): continue
        raise AssertionError('Negative control accepted: ' + name)
    result = dict(status='PASS_V136_ALL82_CENSUS_TWO_MODERN_ISSUER_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol), auditor_sha256=sha(__file__),
        source_facts_sha256=sha(audit['source_facts']), financial_receipt_sha256=sha(audit['financial_receipt']),
        census_targets=82, inherited_unknown_reviews=42, newly_date_audited_events_screened=40,
        source_documents_reparsed=2, source_pages_reparsed_and_pixels_rebuilt=6,
        accepted_events=bundle['accepted_events'], other_unknown_events_preserved=80,
        other38_complete_financial_review_claimed=False, negative_controls_rejected=[n for n, b in controls],
        imports_producer_or_executor=False, socket_and_dns_disabled=True, issuer_terms_only=True,
        modern_ledger_implemented=False, actual_broker_reconciled=False, new_http_requests=0,
        new_account_replays=0, new_model_fits=0, qualified_win_rate=None, model_promoted=False)
    with (ROOT / audit['output']).open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False); f.write('\n')
    print({k:v for k, v in result.items() if k not in ('accepted_events', 'negative_controls_rejected')},
        'negative_controls', len(controls))


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Source audit must be offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
