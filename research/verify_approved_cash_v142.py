"""Offline primary proposal/adoption/implementation audit for the earliest gap."""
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


def read(name): return json.loads((ROOT / name).read_bytes())
def sha(name): return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
def compact(text): return ''.join(text.split())


def check_event(event, documents, pages):
    expected = dict(event_id='v142_sz002422_2013-05-21', symbol='sz002422', announcement_id='62491273',
        announcement_date='2013-05-15', record_date='2013-05-20', ex_date='2013-05-21', pay_date='2013-05-21',
        cash_per_share='.25', bonus_per_share='0', transfer_per_share='0', announced_net_cash_per_share='.2375',
        announced_short_supplement_per_old_share='.0375', announced_medium_supplement_per_old_share='.0125',
        tax_regime='legacy', investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL', market_scope='A_SHARE',
        primary_verified=True, tax_conflict=False, source_file=documents['62491273']['source_file'],
        primary_sha256=documents['62491273']['source_sha256'], complete_evidence_latest_publication='2013-05-15',
        retrospective_settlement_only=True, literal_zero_components=True, share_credit_clock_applicable=False,
        new_share_trading_clock_applicable=False, actual_cash_credit_verified=False, actual_tax_debit_verified=False,
        individual_fractional_allocation_verified=False, new_share_tax_age_verified=False,
        full_PIT_certified=False, original_signal_pit_available=False)
    assert {k:v for k,v in event.items() if k not in ('field_evidence','source_bindings','approval_chain')} == expected
    assert event['approval_chain'] == dict(method='EXPLICIT_ZERO_PROPOSAL_APPROVED_BY_SAME_AGM_AND_MATCHING_IMPLEMENTATION',
        plan_year=2012, board_id='62226265', adoption_id='62341694', implementation_id='62491273',
        meeting_date='2013-04-09', base_shares=480000000, unamended_plan_reviewed=True, blank_or_omitted_means_zero=False)
    assert event['source_bindings'] == [dict(announcement_id=aid, page=n, start=0, end=len(t), quote=t)
        for aid in ('62226265','62341694','62491273') for n,t in enumerate(pages[aid],1)]
    patterns = dict(
        cash_per_share=('62491273', r'向全体股东每10股派([0-9.]+)元人民币现金'),
        base=('62491273', r'以公司现有总股本([0-9,]+)股为基数'),
        announced_net_cash_per_share=('62491273', r'先按每10股派([0-9.]+)元'),
        announced_short_supplement_per_old_share=('62491273', r'持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元'),
        announced_medium_supplement_per_old_share=('62491273', r'持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元'),
        investor_scope=('62491273', r'持有非股改、非新股限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收'),
        fifo=('62491273', r'根据先进先出的原则，以投资者证券账户为单位计算持股期限'),
        record_date=('62491273', r'本次权益分派股权登记日为：2013年5月20日'),
        ex_date=('62491273', r'除权除息日为：2013年5月21日'),
        pay_date=('62491273', r'本公司此次委托中国结算深圳分公司代派的现金红利将于2013年5月21日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
        implementation_approval=('62491273', r'2012年年度权益分派方案已获2013年4月9日召开的2012年度股东大会审议通过'),
        board_scheme=('62226265', r'以2012年12月31日股本总数([0-9,]+)股为基数，拟向全体股东每10股派发现金红利([0-9.]+)元（含税）'),
        bonus_and_transfer_zero=('62226265', r'不进行资本公积金转增股本，不送股'),
        approval_date=('62341694', r'现场会议召开时间：2013年4月9日'),
        approval_plan=('62341694', r'5、审议通过了《2012年度利润分配的预案》'),
        approval_no_denial=('62341694', r'本次股东大会未出现否决议案的情形'))
    assert set(event['field_evidence']) == set(patterns)
    values = {}
    for field, (aid, expression) in patterns.items():
        reference = event['field_evidence'][field]; assert reference['announcement_id'] == aid
        fragments = reference['fragments']; assert fragments
        strings = []
        for f in fragments:
            assert type(f['page']) is int and 1 <= f['page'] <= len(pages[aid])
            text = pages[aid][f['page']-1]
            assert type(f['start']) is type(f['end']) is int and 0 <= f['start'] < f['end'] <= len(text)
            assert text[f['start']:f['end']] == f['quote']
            strings.append(compact(f['quote']))
        value = ''.join(strings); match = re.fullmatch(expression, value); assert match, field
        assert len(re.findall(expression, compact(''.join(pages[aid])))) == 1
        values[field] = match
    gross = D(values['cash_per_share'][1]) / 10
    assert gross == D(event['cash_per_share'])
    board_base, board_cash = values['board_scheme'].groups()
    assert int(board_base.replace(',','')) == int(values['base'][1].replace(',','')) == 480000000
    assert D(board_cash) / 10 == gross
    for field, ratio in [('announced_net_cash_per_share','.95'),
        ('announced_short_supplement_per_old_share','.15'), ('announced_medium_supplement_per_old_share','.05')]:
        assert D(values[field][1]) / 10 == D(event[field]) == gross * D(ratio)
    assert max(d['published_date'] for d in documents.values()) == event['complete_evidence_latest_publication']


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT) == (ROOT/protocol).read_bytes()
    for name, digest in spec['frozen_sha256'].items(): assert sha(name) == digest, name
    queue = pd.read_csv(ROOT/spec['queue'])
    first = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date','symbol']).iloc[0]
    assert (first.symbol,first.date) == ('sz002422','2013-05-20')
    bundle = read(spec['source_facts']); assert bundle['source_scope'] == 'ISSUER_APPROVED_EXPLICIT_ZERO_CASH_TERMS_ONLY'
    assert len(bundle['documents']) == 3 and len(bundle['accepted_events']) == 1
    old_catalog = next(r for r in read(spec['catalog']) if r['symbol'] == 'sz002422')
    metadata = {r['announcement_id']:r for r in old_catalog['announcements']}
    results = {r['announcement_id']:r for r in read(spec['collection'])['results']}
    original = next(r for r in read(spec['original_documents']) if r['announcement_id'] == '62491273')
    assert read(spec['collection'])['protocol_sha256'] == sha(spec['collection_protocol'])
    documents, pages = {}, {}
    for d, role, aid in zip(bundle['documents'], ('board','approval','implementation'), ('62226265','62341694','62491273'), strict=True):
        assert d['role'] == role and d['announcement_id'] == aid
        assert all(d[k] == metadata[aid][k] for k in ('symbol','announcement_id','title','published_date','url'))
        assert d['symbol'] == 'sz002422' and sha(d['source_file']) == d['source_sha256']
        if role != 'implementation':
            r = results[aid]; assert r['ok'] and r['returncode'] == 0 and r['attempts'] == 1
            assert r['url'] == d['url'] and r['response']['http_status'] == 200
            assert r['response']['file'] == d['source_file'] and r['response']['sha256'] == d['source_sha256']
        else:
            assert original['source_file'] == d['source_file'] and original['source_sha256'] == d['source_sha256']
        text = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert text == d['pages'] and '证券代码：002422' in compact(text[0])
        documents[aid], pages[aid] = d, text
    visual = read(spec['visual_receipt'])
    assert visual['complete_text_documents'] == 3 and visual['complete_text_pages'] == sum(map(len,pages.values())) == 15
    assert [(r['announcement_id'],r['page']) for r in visual['actually_displayed_relevant_pages']] == [
        ('62226265',3),('62341694',1),('62341694',3),('62491273',1),('62491273',2)]
    for r in visual['actually_displayed_relevant_pages']:
        assert r['visually_reviewed'] is True and sha(r['visual_file']) == r['visual_sha256']
    event = bundle['accepted_events'][0]; check = lambda e: check_event(e, documents, pages); check(event)
    controls = []
    for field,value in [('symbol','sz002423'),('cash_per_share','.30'),('bonus_per_share','.1'),
        ('transfer_per_share','.1'),('announced_net_cash_per_share','.225'),('announced_short_supplement_per_old_share','.025'),
        ('announced_medium_supplement_per_old_share','.02'),('record_date','2013-04-03'),('pay_date','2013-05-22'),
        ('tax_regime','modern'),('investor_scope','QFII'),('literal_mixed_coefficients',True),
        ('credit_date','2013-05-21'),('full_PIT_certified',True),('actual_cash_credit_verified',True)]:
        e=deepcopy(event);e[field]=value;controls.append((field,e))
    for field,value in [('adoption_id','other'),('base_shares',480000001),('plan_year',2011),('meeting_date','2013-04-03'),
        ('unamended_plan_reviewed',False),('blank_or_omitted_means_zero',True)]:
        e=deepcopy(event);e['approval_chain'][field]=value;controls.append(('chain_'+field,e))
    for field in ('bonus_and_transfer_zero','approval_plan','implementation_approval'):
        e=deepcopy(event);e['field_evidence'][field]['fragments'][0]['quote']='unverified';controls.append(('quote_'+field,e))
    e=deepcopy(event);e['source_bindings'].pop();controls.append(('incomplete_originals',e))
    for label,modified in controls:
        assert modified != event
        try: check(modified)
        except (AssertionError,KeyError,TypeError,ValueError): continue
        raise AssertionError('Invalid approval source accepted: '+label)
    report = dict(status='PASS_V142_PRIMARY_APPROVAL_CHAIN_EXPLICIT_ZERO_CASH',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),source_facts_sha256=sha(spec['source_facts']),accepted_events=[event],
        source_pdfs_reparsed=3,source_pages_reparsed=15,visual_pages_bound=5,negative_controls_rejected=[n for n,e in controls],
        source_evidence_is_broker_receipt=False,historical_signal_pit_certified=False,new_account_replays=0,
        new_http_requests=0,qualified_win_rate=None,model_promoted=False)
    target=ROOT/spec['output']
    with target.open('x') as stream:json.dump(report,stream,ensure_ascii=False,indent=2);stream.write('\n')
    print({k:v for k,v in report.items() if k not in ('accepted_events','negative_controls_rejected')},'controls',len(controls))


if __name__ == '__main__':
    def offline(*args,**kwargs): raise AssertionError('Primary approval audit must be offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):
        run(sys.argv[1])
