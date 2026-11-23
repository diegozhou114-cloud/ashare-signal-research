"""Independent PDF/identity/financial-clock audit; no recorder or ledger imports."""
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
FALSE_FIELDS = ('actual_cash_credit_verified','actual_tax_debit_verified',
    'individual_fractional_allocation_verified','new_share_tax_age_verified','full_PIT_certified',
    'original_signal_pit_available','tax_conflict')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def compact(text): return re.sub(r'\s+', '', text)


def quote(binding, parsed):
    pages = parsed[binding['announcement_id']]; fragments = binding['fragments']
    assert fragments and len({p['page'] for p in fragments}) == len(fragments)
    text = ''
    for p in fragments:
        assert 1 <= p['page'] <= len(pages) and 0 <= p['start'] < p['end'] <= len(pages[p['page']-1])
        assert pages[p['page']-1][p['start']:p['end']] == p['quote']
        text += p['quote']
    return compact(text)


def check_event(e, target, docs, parsed):
    transfer = target['symbol'] == 'sz002665'; ident = target['primary_announcement_id']; doc = docs[ident]
    for k in ('symbol','record_date','ex_date'): assert e[k] == target[k]
    assert e['announcement_id'] == ident and e['announcement_date'] == doc['published_date']
    assert e['event_id'] == 'v128_' + e['symbol'] + '_' + e['ex_date']
    assert (e['source_file'],e['primary_sha256']) == (doc['source_file'],doc['source_sha256'])
    assert e['primary_verified'] is True and e['market_scope'] == 'A_SHARE'
    assert e['investor_scope'] == 'ORDINARY_UNRESTRICTED_INDIVIDUAL'
    assert all(e[k] is False for k in FALSE_FIELDS) and e['retrospective_settlement_only'] is True
    expected_bindings = [dict(announcement_id=i,page=n,start=0,end=len(t),quote=t)
        for i in target['announcement_ids'] for n,t in enumerate(parsed[i],1)]
    assert e['source_bindings'] == expected_bindings
    ev = e['field_evidence']; texts = {k:quote(b,parsed) for k,b in ev.items()}
    full = compact(''.join(parsed[ident]))
    required = {
        'cash_per_share': r'向全体股东每10股派(?:发现金红利)?([0-9.]+)元人民币现金',
        'announced_net_cash_per_share': r'(?:持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收，)?先按每10股派([0-9.]+)元',
        'announced_short_supplement_per_old_share': r'持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元',
        'announced_medium_supplement_per_old_share': r'持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元',
    }
    for field, pattern in required.items():
        m = re.fullmatch(pattern,texts[field]); assert m and D(m[1])/10 == D(e[field]), field
        assert ev[field]['announcement_id'] == ident
    scope = '持有非股改、非首发限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收'
    assert texts['investor_scope'] == scope and texts['fifo'] == '根据先进先出的原则，以投资者证券账户为单位计算持股期限'
    assert scope + '，先按每10股派' in texts['announced_net_cash_per_share'] or transfer
    assert D(e['announced_net_cash_per_share']) == D(e['cash_per_share'])*D('.95')
    assert D(e['announced_short_supplement_per_old_share']) == D(e['cash_per_share'])*D('.15')
    assert D(e['announced_medium_supplement_per_old_share']) == D(e['cash_per_share'])*D('.05')
    assert e['bonus_per_share'] == '0' and e['announcement_date'] < e['record_date'] < e['ex_date'] < '2015-09-08'
    record_pattern = r'本次权益分派' + ('股权' if transfer else 'A股股权') + r'登记日为：(\d{4})年(\d+)月(\d+)日'
    m = re.fullmatch(record_pattern,texts['record_date']); assert m
    assert datetime(*map(int,m.groups())).date().isoformat() == e['record_date']
    ex_pattern = r'除权除息日为：' if transfer else r'本次权益分派A股股权登记日为：2015年6月4日，除息日为：'
    m = re.fullmatch(ex_pattern+r'(\d{4})年(\d+)月(\d+)日',texts['ex_date']); assert m
    assert datetime(*map(int,m.groups())).date().isoformat() == e['ex_date']
    pay_pattern = '本公司此次委托中国结算深圳分公司代派的' + ('现金' if transfer else 'A股股东现金')
    m = re.fullmatch(pay_pattern+r'红利将于(\d{4})年(\d+)月(\d+)日通过股东托管证券公司（或其他托管机构）直接划入其资金账户',texts['pay_date']); assert m
    assert datetime(*map(int,m.groups())).date().isoformat() == e['pay_date'] == e['ex_date']
    proof = e['literal_zero_components']; assert proof['literal'] is True
    if transfer:
        assert texts['table_header'] == '本次变动前本次变动增减（+，-）本次变动后数量比例送红股公积金转赠股数量比例'
        assert texts['table_total'] == '三、股份总数266,700,000100.00%0400,050,000666,750,000100.00%'
        assert proof == dict(components=['bonus_per_share'],literal=True,basis='EXPLICIT_ZERO_IN_LABELED_TOTAL_CAPITAL_TABLE',table_bonus_added=0,before=266700000,transfer_added=400050000,after=666750000)
        m = re.fullmatch(r'以资本公积金向全体股东每10股转增([0-9.]+)股',texts['transfer_per_share']); assert m
        assert D(m[1])/10 == D(e['transfer_per_share']) and D(e['transfer_per_share'])*proof['before'] == proof['transfer_added']
        assert proof['before'] + proof['transfer_added'] + proof['table_bonus_added'] == proof['after']
        assert e['literal_mixed_coefficients'] is True
        assert texts['credit_date'] == '本次所送（转）股于2015年4月30日直接记入股东证券账户'
        assert texts['first_trading_date'] == '本次所送（转）的无限售流通股的起始交易日为2015年4月30日'
        assert texts['allocation'] == '若尾数相同时则在尾数相同者中由系统随机排序派发'
        assert e['credit_date'] == e['first_trading_date'] == e['ex_date']
        assert texts['base'] == '以公司现有总股本266,700,000股为基数'
    else:
        assert e['transfer_per_share'] == '0' and not e.get('literal_mixed_coefficients')
        assert 'credit_date' not in e and 'first_trading_date' not in e
        assert e['share_credit_clock_applicable'] is e['new_share_trading_clock_applicable'] is False
        assert proof == dict(components=['bonus_per_share','transfer_per_share'],literal=True,
            basis='EXPLICIT_NEGATIVE_SAME_EVENT_LATER_CONFIRMATION',evidence_announcement_id='1201127605',evidence_publication_date='2015-06-10')
        assert texts['explicit_no_shares'] == '2014年度不送红股也不进行资本公积转增股本。'
        assert texts['same_event'] == '以2014年12月31日总股本756,909,905股为基数，向全体股东每10股派发现金红利0.30元（含税），共计派发现金人民币22,707,297.15元'
        assert texts['base'] == '以公司现有总股本756,909,905股为基数'
        assert D('756909905')*D(e['cash_per_share']) == D('22707297.15')
        assert texts['implementation_reference'] == '公司于2015年5月28日发布《方大集团股份有限公司2014年度权益分派实施公告》(公告编号：2015-18)'
        assert all(ev[k]['announcement_id'] == '1201127605' for k in ('explicit_no_shares','same_event','implementation_reference'))
        assert '本次权益分派B股最后交易日为：2015年6月4日，股权登记日为：2015年6月9日' in full
    latest = max(docs[b['announcement_id']]['published_date'] for b in ev.values())
    assert e['complete_evidence_latest_publication'] == latest
    for k,b in ev.items():
        if k not in ('explicit_no_shares','same_event','implementation_reference'): assert b['announcement_id'] == ident


def check_bundle(bundle, inventory, prior, parsed):
    targets = inventory['targets']; rows = bundle['readiness']
    assert len(rows) == len(targets) == 44
    assert len(bundle['accepted_events']) == 2
    accepted = {e['symbol']:e for e in bundle['accepted_events']}; assert set(accepted) == {'sz002665','sz000055'}
    docs = {d['announcement_id']:d for d in bundle['documents']}; assert len(docs) == 27
    for row,target in zip(rows,targets,strict=True):
        assert (row['symbol'],row['record_date'],row['ex_date']) == (target['symbol'],target['record_date'],target['ex_date'])
        if target['review_origin'] == 'INHERIT_V118A_INCOMPLETE_REVIEW':
            old = next(r for r in prior['readiness'] if (r['symbol'],r['ex_date']) == (row['symbol'],row['ex_date']))
            assert row == old and row['complete_terms_verified'] is False; continue
        assert {k:row[k] for k in target} == target
        ready = row['symbol'] in accepted
        assert row['complete_terms_verified'] is row['settlement_simulation_candidate'] is ready
        assert row['actual_broker_reconciled'] is row['full_PIT_certified'] is False
        assert (row['status'] == 'COMPLETE_ISSUER_TERMS_SIMULATION_CANDIDATE') is ready
        assert row['source_bindings'] == [dict(announcement_id=i,page=n,start=0,end=len(t),quote=t)
            for i in target['announcement_ids'] for n,t in enumerate(parsed[i],1)]
        if ready: check_event(accepted[row['symbol']],target,docs,parsed)


def run(protocol):
    audit = read(protocol); spec = read(audit['source_protocol'])
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT) == (ROOT/protocol).read_bytes()
    for p,digest in {**spec['frozen_sha256'],**audit['frozen_sha256']}.items(): assert sha(p) == digest,p
    inventory, prior = read(spec['inventory']), read(spec['prior_source_facts'])
    queue = pd.read_csv(ROOT/spec['queue']); actual = queue[queue.reason.eq('UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')].sort_values(['date','symbol'])
    assert list(zip(actual.symbol,actual.date)) == [(t['symbol'],t['record_date']) for t in inventory['targets']]
    manifest,visual,dates = read(spec['page_manifest']),read(spec['visual_receipt']),read(spec['date_facts'])
    bundle,receipt = read(audit['source_facts']),read(audit['financial_receipt'])
    assert receipt['inherited_visual_receipt_sha256'] == sha(spec['visual_receipt'])
    assert visual['page_manifest_sha256'] == sha(spec['page_manifest'])
    parsed, total = {},0
    for d,packet,reviewed in zip(bundle['documents'],manifest['documents'],visual['documents'],strict=True):
        meta = packet['document']; assert {k:d[k] for k in meta} == meta
        ident = d['announcement_id']; assert sha(d['source_file']) == d['source_sha256']
        assert d['source_role'] == next(r['source_role'] for r in dates['documents'] if r['announcement_id']==ident)
        pages = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]; parsed[ident] = pages
        assert d['complete_financial_text_reviewed'] is True and d['pages'] == packet['pages']
        assert d['symbol'][2:] in re.findall(r'(?:证券|股票)代码[:：]?(\d{6})',compact(pages[0]))
        for b in d['metadata_bindings']:
            m = read(b['file'])[b['row']]
            assert m['symbol'] == d['symbol'] and str(m['announcement_id']) == ident
            assert (m.get('source_sha256') or m.get('sha256')) == d['source_sha256']
            assert m['published_date'] == d['published_date']
        for n,(t,p,v) in enumerate(zip(pages,d['pages'],reviewed['pages'],strict=True),1):
            assert p['page'] == n and (ROOT/p['text_file']).read_bytes() == t.encode()
            assert sha(p['text_file']) == p['text_sha256'] and sha(p['visual_file']) == p['visual_sha256']
            assert v == dict(p,visually_reviewed=True)
        total += len(pages)
    assert total == receipt['total_source_pages'] == 72 and receipt['total_source_documents'] == 27
    assert receipt['new_visual_pages'] == len(receipt['newly_reviewed_table_pages']) == 6
    assert [(p['announcement_id'],p['page']) for p in receipt['newly_reviewed_table_pages']] == [('1200889742',1),('1200889742',2),('1201127605',1),('1201072065',1),('1201072065',2),('1202348048',2)]
    for p in receipt['newly_reviewed_table_pages']: assert sha(p['visual_file']) == p['visual_sha256']
    check_bundle(bundle,inventory,prior,parsed)
    controls = []
    for n,field,value in [(0,'symbol','sz000000'),(0,'cash_per_share','.17'),(0,'bonus_per_share','.1'),
        (0,'transfer_per_share','1.6'),(0,'announced_net_cash_per_share','.144'),(0,'announced_short_supplement_per_old_share','.02'),
        (0,'announced_medium_supplement_per_old_share','.01'),(0,'credit_date','2015-04-29'),(0,'first_trading_date','2015-04-29'),
        (0,'record_date','2015-04-20'),(0,'ex_date','2015-04-21'),(0,'announcement_id','1200831188'),
        (1,'record_date','2015-06-09'),(1,'pay_date','2015-06-09'),(1,'announced_net_cash_per_share','.027'),
        (1,'credit_date','2015-06-05'),(1,'complete_evidence_latest_publication','2015-05-28'),
        (1,'original_signal_pit_available',True),(1,'retrospective_settlement_only',False),(1,'investor_scope','FOREIGN_PERSON')]+[(0,k,True) for k in FALSE_FIELDS if k != 'tax_conflict']:
        b = deepcopy(bundle); assert b['accepted_events'][n].get(field) != value
        b['accepted_events'][n][field] = value; controls.append((str(n)+'_'+field,b))
    for field,value in [('quote','伪造表格'),('start',0),('page',1)]:
        b=deepcopy(bundle); q=b['accepted_events'][0]['field_evidence']['table_total']['fragments'][0]
        assert q[field] != value; q[field]=value; controls.append(('table_'+field,b))
    b=deepcopy(bundle); b['accepted_events'][0]['literal_zero_components']['table_bonus_added']=None; controls.append(('blank_is_not_zero',b))
    b=deepcopy(bundle); b['accepted_events'][1]['field_evidence']['explicit_no_shares']['announcement_id']='1201072065'; controls.append(('zero_evidence_wrong_document',b))
    b=deepcopy(bundle); b['readiness'][0]['complete_terms_verified']=True; controls.append(('unknown_promoted',b))
    b=deepcopy(bundle); b['accepted_events'].append(deepcopy(b['accepted_events'][0])); controls.append(('duplicate_event',b))
    for name,b in controls:
        assert b != bundle
        try: check_bundle(b,inventory,prior,parsed)
        except (AssertionError,KeyError,ValueError): continue
        raise AssertionError('Negative control accepted: '+name)
    result = dict(status='PASS_V128_ALL44_TWO_COMPLETE_ISSUER_EVENTS',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),auditor_sha256=sha(__file__),source_facts_sha256=sha(audit['source_facts']),
        reviewed_targets=44,inherited_incomplete_reviews=24,new_source_documents=27,new_source_pages_reparsed=total,
        accepted_events=bundle['accepted_events'],unknown_events_preserved=42,negative_controls_rejected=[n for n,b in controls],
        imports_producer_or_executor=False,new_http_requests=0,new_account_replays=0,actual_broker_reconciled=False,
        new_model_fits=0,qualified_win_rate=None,model_promoted=False)
    with (ROOT/audit['output']).open('x') as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print({k:v for k,v in result.items() if k!='accepted_events'})


if __name__ == '__main__':
    def offline(*args,**kwargs): raise AssertionError('Source audit is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline): run(sys.argv[1])
