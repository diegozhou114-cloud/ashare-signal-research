"""Independent original-PDF and closed-table audit; no recorder or ledger imports."""
from copy import deepcopy
from datetime import datetime, timezone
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
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('actual_cash_credit_verified', 'actual_tax_debit_verified',
    'individual_fractional_allocation_verified', 'new_share_tax_age_verified', 'full_PIT_certified')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def compact(value): return re.sub(r'\s+', '', value)


def quote(binding, pages):
    pieces = binding['fragments']
    assert pieces and len({p['page'] for p in pieces}) == len(pieces)
    for p in pieces:
        assert 1 <= p['page'] <= len(pages) and 0 <= p['start'] < p['end'] <= len(pages[p['page'] - 1])
        assert pages[p['page'] - 1][p['start']:p['end']] == p['quote']
    return compact(''.join(p['quote'] for p in pieces))


def check_event(event, pages, doc):
    assert (event['symbol'], event['announcement_id'], event['source_file'], event['primary_sha256']) == tuple(doc[k] for k in ('symbol', 'announcement_id', 'source_file', 'source_sha256'))
    assert event['symbol'][2:] in re.findall(r'(?:证券|股票)代码[:：]?(\d{6})', compact(pages[0]))
    assert event['announcement_date'] == doc['published_date']
    assert event['event_id'] == 'v118_' + event['symbol'] + '_' + event['ex_date']
    assert event['source_bindings'] == [dict(page=n, start=0, end=len(t), quote=t) for n, t in enumerate(pages, 1)]
    evidence = {k:quote(v, pages) for k, v in event['field_evidence'].items()}
    fields = {
        'cash_per_share': r'向全体股东每10股派([0-9.]+)元人民币现金',
        'announced_net_cash_per_share': r'先按每10股派([0-9.]+)元',
        'announced_short_supplement_per_old_share': r'持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元',
        'announced_medium_supplement_per_old_share': r'持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元',
        'transfer_per_share': r'以资本公积金向全体股东每10股转增([0-9.]+)股',
    }
    text = compact(''.join(pages))
    for field, pattern in fields.items():
        match = re.fullmatch(pattern, evidence[field])
        assert match and D(match[1]) / 10 == D(event[field]), field
        assert re.findall(pattern, text) == [match[1]], 'Conflicting context: ' + field
    prefixes = {
        'record_date': r'本次权益分派股权登记日为：', 'ex_date': r'除权除息日为：',
        'pay_date': r'本公司此次委托中国结算深圳分公司代派的现金红利将于',
        'credit_date': r'本次(?:转增股份|所送（转）股)于',
        'first_trading_date': r'本次(?:转增|所送（转）)的无限售流通股的起始交易日为',
    }
    suffixes = {'record_date':'', 'ex_date':'', 'pay_date':'通过股东托管证券公司（或其他托管机构）直接划入其资金账户',
                'credit_date':'直接记入股东证券账户', 'first_trading_date':''}
    for field, prefix in prefixes.items():
        m = re.fullmatch(prefix + r'(\d{4})年(\d{1,2})月(\d{1,2})日' + suffixes[field], evidence[field])
        assert m and datetime(*map(int, m.groups())).date().isoformat() == event[field], field
    assert event['announcement_date'] <= event['record_date'] < event['ex_date'] == event['pay_date'] == event['credit_date'] == event['first_trading_date'] < '2015-09-08'
    assert event['investor_scope'] == 'ORDINARY_UNRESTRICTED_INDIVIDUAL'
    assert evidence['investor_scope'] == '持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收'
    assert evidence['fifo'] == '根据先进先出的原则，以投资者证券账户为单位计算持股期限'
    assert evidence['allocation'] == '若尾数相同时则在尾数相同者中由系统随机排序派发'
    zero = event['derived_zero_component']
    assert all(zero[k] == event[k] for k in ('symbol','record_date','ex_date','announcement_id','source_file'))
    assert zero['source_sha256'] == event['primary_sha256']
    assert zero['component'] == 'bonus_per_share' and zero['value'] == event['bonus_per_share'] == '0'
    assert zero['literal_zero'] is False and zero['status'] == 'DERIVED_ZERO_FROM_CLOSED_EVENT_CAPITAL_CHANGE_TABLE'
    assert zero['scope'] == 'SAME_EVENT_SAME_SHARE_BASE_CLOSED_CHANGE_TABLE'
    assert zero['other_changes_excluded_by_reviewed_table'] is True and zero['use_published_added_count_not_ratio_rounding'] is True
    if event['symbol'] == 'sz002701':
        assert evidence['table_header'] == '本次变动前本次变动增减（+，—）本次变本动后数量比例%资本公积金转股数量比例%'
        m = re.fullmatch(r'三、总股本([0-9,]+)100([0-9,]+)(613,340,000)100', evidence['table_total'])
        # Adjacent integers are delimited by their independently published row tokens.
        assert evidence['table_total'] == '三、总股本306,670,000100306,670,000613,340,000100'
        counts = (306670000, 306670000, 613340000)
    else:
        assert event['symbol'] == 'sz002475'
        assert evidence['table_header'] == '本次变动前本次变动增加本次变动后数量比例送股公积金转股数量比例'
        m = re.fullmatch(r'三、股份总数([0-9,]+)100%([0-9,]+)100%', evidence['table_total'])
        assert evidence['table_total'] == '三、股份总数547,470,000100%218,988,000766,458,000100%'
        counts = (547470000, 218988000, 766458000)
    assert m
    before, added, after = counts
    assert before + added == after and D(event['transfer_per_share']) * before == added
    assert zero['published_integer_identity'] == dict(before=before, known_added=added, after=after, residual_shares=0)
    assert zero['source_bindings'] == [event['field_evidence'][k] for k in ('transfer_per_share','table_header','table_total')]
    for flag in ('cash_inferred','individual_allocation_certified','share_credit_certified','tax_settlement_certified','account_settlement_ready'):
        assert zero[flag] is False
    assert event['primary_verified'] is True and event['literal_mixed_coefficients'] is True
    assert event['dispatch_flag_meaning'] == 'INTERNAL_LEGACY_CASH_COEFFICIENT_PATH_NOT_LITERAL_ZERO_PROVENANCE'
    assert all(event[k] is False for k in FALSE_FIELDS)


def check_bundle(bundle, spec, parsed):
    expected = spec['targets']; rows = bundle['readiness']
    assert len(rows) == 26 and [{k:r[k] for k in t} for r, t in zip(rows, expected, strict=True)] == expected
    assert len(bundle['documents']) == 27 and len({d['announcement_id'] for d in bundle['documents']}) == 27
    accepted = {e['symbol']:e for e in bundle['accepted_events']}
    assert len(bundle['accepted_events']) == 2 and set(accepted) == {'sz002701','sz002475'}
    for r in rows:
        ready = r['symbol'] in accepted
        assert r['complete_terms_verified'] is ready and r['settlement_simulation_candidate'] is ready
        assert r['actual_broker_reconciled'] is False and r['full_PIT_certified'] is False
        assert (r['status'] == 'COMPLETE_TERMS_IN_EXISTING_SHORT_DOMAIN') is ready
        expected_quotes = [dict(announcement_id=i, page=n, start=0, end=len(t), quote=t)
            for i in r['announcement_ids'] for n, t in enumerate(parsed[i], 1)]
        assert r['source_bindings'] == expected_quotes
        if ready:
            e = accepted[r['symbol']]
            assert (e['record_date'],e['ex_date']) == (r['record_date'],r['ex_date'])
            d = next(d for d in bundle['documents'] if d['announcement_id'] == e['announcement_id'])
            check_event(e, parsed[e['announcement_id']], d)


def run(protocol):
    audit = read(protocol); spec = read(audit['source_protocol'])
    assert subprocess.check_output(['git','show','HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in audit['frozen_sha256'].items(): assert sha(path) == digest, path
    queue = pd.read_csv(ROOT / spec['queue'])
    actual = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date','symbol'])
    assert list(zip(actual.symbol,actual.date)) == [(t['symbol'],t['record_date']) for t in spec['targets']]
    bundle = read(audit['source_facts']); receipt = read(audit['financial_receipt'])
    old = read('data_research/asr_v108/primary_record_rights_packet_20261118/full_pages.json')
    old_review = read('reports_v3/asr_v108/primary_record_rights_packet_20261118/visual_review_receipt.json')
    assert old_review['packet_sha256'] == sha('data_research/asr_v108/primary_record_rights_packet_20261118/full_pages.json')
    old_visuals = {(p['announcement_id'],p['page']):p for p in old_review['pages']}
    newer = read('reports_v3/asr_v116a/record_date_pages_20261118/page_manifest.json')
    new_review = read('reports_v3/asr_v116/primary_record_dates_20261118/visual_review_receipt.json')
    assert new_review['page_manifest_sha256'] == sha('reports_v3/asr_v116a/record_date_pages_20261118/page_manifest.json')
    new_docs = {d['document']['announcement_id']:d for d in newer['documents']}
    reviewed = {d['announcement_id']:d for d in new_review['documents']}
    parsed, total, sources = {}, 0, {}
    for d, registered in zip(bundle['documents'], spec['documents'], strict=True):
        assert {k:d[k] for k in registered} == registered and sha(d['source_file']) == d['source_sha256']
        ident = d['announcement_id']; pages = [p.extract_text() or '' for p in PdfReader(ROOT / d['source_file']).pages]
        parsed[ident] = pages
        assert d['complete_text_reviewed'] is True and d['inherited_page_visuals'] is True
        assert len(pages) == len(d['pages'])
        assert d['metadata_bindings']
        for b in d['metadata_bindings']:
            meta = read(b['file']); row = meta[b['container']][b['row']]['source'] if b.get('container') else meta[b['row']]
            assert str(row['announcement_id']) == ident and row['symbol'] == d['symbol']
            assert (row.get('source_sha256') or row.get('sha256')) == d['source_sha256']
            assert row['published_date'] == b['published_date'] == d['published_date']
            assert '/finalpage/' + d['published_date'] + '/' + ident in row['url']
            sources[b['file']] = sha(b['file'])
        for n, (text, page) in enumerate(zip(pages, d['pages'], strict=True), 1):
            assert page['page'] == n and page['text_sha256'] == hashlib.sha256(text.encode()).hexdigest()
            assert sha(page['visual_file']) == page['visual_sha256']
            if ident in new_docs:
                original = new_docs[ident]['pages'][n - 1]
                assert (ROOT / original['text_file']).read_bytes() == text.encode()
                assert sha(original['text_file']) == original['text_sha256']
                assert reviewed[ident]['pages'][n - 1] == dict(original, visually_reviewed=True)
            else:
                original = next(p for p in old if (p['announcement_id'],p['page']) == (ident,n))
                assert original['pypdf_text'] == text and old_visuals[ident,n]['visually_reviewed'] is True
            assert (page['visual_file'],page['visual_sha256']) == (original['visual_file'],original['visual_sha256'])
        total += len(pages)
    assert total == receipt['total_source_pages'] == 85 and receipt['total_source_documents'] == 27
    assert receipt['new_visual_pages'] == 3
    assert [(p['announcement_id'],p['page']) for p in receipt['newly_reviewed_table_pages']] == [('64001735',2),('64026446',2),('64026446',3)]
    for p in receipt['newly_reviewed_table_pages']: assert sha(p['visual_file']) == p['visual_sha256']
    check_bundle(bundle, spec, parsed)
    controls = []
    for field, value in [('symbol','sh000000'),('cash_per_share','2'),('bonus_per_share','.1'),
        ('transfer_per_share','.9'),('announced_net_cash_per_share','.9'),
        ('announced_short_supplement_per_old_share','.1'),('announced_medium_supplement_per_old_share','.1'),
        ('pay_date','2014-05-16'),('credit_date','2014-05-16'),('first_trading_date','2014-05-16'),
        ('announcement_date','2014-05-08'),('investor_scope','QFII')]+[(k,True) for k in FALSE_FIELDS]:
        b = deepcopy(bundle); b['accepted_events'][0][field] = value; controls.append((field,b))
    for flag, value in [('literal_zero',True),('cash_inferred',True),('other_changes_excluded_by_reviewed_table',False)]:
        b = deepcopy(bundle); b['accepted_events'][0]['derived_zero_component'][flag] = value; controls.append((flag,b))
    for field, value in [('quote','伪造股本表'),('start',0),('page',1)]:
        b = deepcopy(bundle); b['accepted_events'][0]['field_evidence']['table_total']['fragments'][0][field] = value; controls.append(('table_' + field,b))
    b = deepcopy(bundle); b['accepted_events'][0]['derived_zero_component']['published_integer_identity']['known_added'] += 1; controls.append(('capital_integer',b))
    b = deepcopy(bundle); b['readiness'][0]['complete_terms_verified'] = True; controls.append(('unknown_promoted',b))
    b = deepcopy(bundle); b['accepted_events'].append(deepcopy(b['accepted_events'][0])); controls.append(('duplicate_event',b))
    for name, b in controls:
        try: check_bundle(b, spec, parsed)
        except (AssertionError, KeyError, ValueError): continue
        raise AssertionError('Negative control accepted: ' + name)
    result = dict(status='PASS_V118A_ALL26_REVIEWED_TWO_COMPLETE_DERIVED_ZERO_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol), auditor_sha256=sha(__file__),
        source_facts_sha256=sha(audit['source_facts']), financial_receipt_sha256=sha(audit['financial_receipt']),
        source_documents=27, source_pages_reparsed=total, reviewed_targets=26, accepted_events=bundle['accepted_events'],
        unknown_events_preserved=24, negative_controls_rejected=[n for n, b in controls], metadata_sha256=sources,
        imports_producer_or_executor=False, new_http_requests=0, new_account_replays=0,
        actual_broker_reconciled=False, qualified_win_rate=None, model_promoted=False)
    with (ROOT / audit['output']).open('x') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False); stream.write('\n')
    print({k:v for k,v in result.items() if k not in ('accepted_events','metadata_sha256')})


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Source audit is offline')
    with patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline), patch.object(socket,'getaddrinfo',offline):
        run(sys.argv[1])
