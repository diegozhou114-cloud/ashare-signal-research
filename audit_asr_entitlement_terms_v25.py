"""Independent quote/unit/clock/unknown audit; no production parser imports."""
from collections import Counter
import csv
from datetime import date,datetime,timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import traceback
import unicodedata

import pymupdf
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v25'
FIELDS=['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced',
    'share_credit_date_announced','first_trading_date_announced']


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads((ROOT/path).read_text())
def norm(text):return re.sub(r'\s+','',unicodedata.normalize('NFKC',text))
def dates(text):
    return [date(*map(int,v)).isoformat() for v in re.findall(r'(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?',unicodedata.normalize('NFKC',text))]


def registered(commit,path):
    raw=subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)
    assert (ROOT/path).read_bytes()==raw,('changed registration',path)
    return json.loads(raw)


def verify_candidate(field,c,pages):
    assert 1<=c['page']<=len(pages) and c['primary_reviewed'] is False
    text=pages[c['page']-1]
    assert 0<=c['start']<c['end']<=len(text) and c['quote']==text[c['start']:c['end']]
    assert 0<=c['context_start']<=c['start'] and c['end']<=c['context_end']<=len(text)
    assert c['context']==text[c['context_start']:c['context_end']]
    q=norm(c['quote']);method=c['method'];eligible=c['eligible_candidate']
    if re.search(r'[BH]股'+re.escape(q),norm(c['context'])):
        assert eligible is False and c['exclusion_reason']=='OTHER_SHARE_CLASS_CONTEXT'
    if method in ['EXPLICIT_PER_UNIT','SHARED_UNIT_COMPOUND_CLAUSE']:
        unit=re.search(r'每(10|1)?股',q);assert unit and int(unit[1] or '1')==c['unit_shares']
        literal=c['literal_amount'];assert Decimal(literal)>=0
        if field=='gross_cash_per_share':
            amount=re.search(r'(\d+(?:\.\d+)?)元',q);assert amount and amount[1]==literal
            if eligible:assert '税前' in q or '含税' in q
            assert '美元' not in q and '港元' not in q
            assert re.search(r'派|现金红利',q)
        else:
            verb='转增' if field=='transfer_per_share' else '(?:送红股|送红|送股|送)'
            amount=re.search(verb+r'(?:股本|股份)?(\d+(?:\.\d+)?)股',q)
            assert amount and amount[1]==literal
        expected=format((Decimal(literal)/c['unit_shares']).normalize(),'f')
        assert c['value']==expected
        if method=='SHARED_UNIT_COMPOUND_CLAUSE':assert field=='gross_cash_per_share' and '送' in q and '派发现金' in q
    elif method=='EXPLICIT_NEGATIVE':
        assert c['value']=='0' and c['literal_amount']=='0' and c['unit_shares']==1
        negative={
            'gross_cash_per_share':r'不(?:派发|派送|分配)现金(?:股利|红利)',
            'bonus_per_share':r'不(?:进行)?(?:派送红股|送红股|送股)'}
        if field=='transfer_per_share':
            assert '公积' in q and '转增' in q and (q.startswith('不') or '不转增' in q)
        else:assert re.fullmatch(negative[field],q)
    elif method=='EXPLICIT_DATE_CLAUSE':
        assert c['unit_shares'] is c['literal_amount'] is None
        assert dates(c['quote'])==[c['value']]
        if field=='share_credit_date_announced':assert '记入' in q or '计入' in q
        elif field=='first_trading_date_announced':assert '上市' in q or '起始交易日' in q
        else:assert field=='cash_pay_date_announced' and ('现金' in q or '派息日' in q)
    elif method=='A_SHARE_COLUMN_TABLE':
        assert c['unit_shares'] is c['literal_amount'] is None and 'A股' in q
        assert re.search(r'A股\d{4}[年/.-]\d{1,2}[月/.-]\d{1,2}日?[—一-]',q)
        values=dates(c['quote']);header=q.split('A股',1)[0]
        assert '现金红利发放日' in header and len(values) in [3,4]
        if field=='first_trading_date_announced':assert '上市日' in header and len(values)==4 and c['value']==values[2]
        else:assert field=='cash_pay_date_announced' and c['value']==values[-1]
    else:raise AssertionError(('unknown candidate method',method))
    assert type(eligible) is bool
    if eligible:assert c['exclusion_reason'] is None
    else:assert c['exclusion_reason'] in ['OTHER_SHARE_CLASS_CONTEXT','GROSS_VS_NET_NOT_EXPLICIT']
    if c['exclusion_reason']=='OTHER_SHARE_CLASS_CONTEXT':assert c['share_class_context'] in ['B','H']


def verify_state(state,candidates):
    values=sorted({c['value'] for c in candidates if c['eligible_candidate']})
    expected='UNKNOWN' if not values else 'UNIQUE_UNREVIEWED' if len(values)==1 else 'CONFLICT_UNREVIEWED'
    assert state['status']==expected and state['values']==values and state['primary_reviewed'] is False
    assert state['value']==(values[0] if len(values)==1 else None)


def verify_review(review,pack,documents,pages_by_id):
    assert review['reviewed_events']==len(review['events'])==len(pack)==7 and review['full_primary_terms_reviewed']==0
    assert review['new_pnl_computed'] is False and review['qualified_win_rate'] is None
    checked=0;verified_fields=0
    for e,original in zip(review['events'],pack):
        for k,v in original.items():
            if k!='visual_reviewed':assert e[k]==v
        assert e['visual_reviewed'] and e['primary_terms_reviewed'] is False
        for flag in ['books_posted','account_cash_tax_verified','account_allocation_verified']:assert e[flag] is False
        aid=e['source_id'];source=documents[aid];pages=pages_by_id[aid]
        assert e['source_file']==source['source_file'] and e['source_sha256']==source['source_sha256']
        assert digest(ROOT/e['image_file'])==e['image_sha256']
        assert [q['page'] for q in e['page_text_quotes']]==[p['page'] for p in e['pages']]
        for q in e['page_text_quotes']:assert q['quote']==pages[q['page']-1]
        for p in e['pages']:
            assert digest(ROOT/p['file'])==p['sha256']
            pdf=pymupdf.open(ROOT/e['source_file'])
            png=pdf[p['page']-1].get_pixmap(matrix=pymupdf.Matrix(1.2,1.2),alpha=False).tobytes('png')
            assert hashlib.sha256(png).hexdigest()==p['sha256'];checked+=1
        assert len(e['assignments'])==len(e['quotes'])
        for assignment,q in zip(e['assignments'],e['quotes']):
            assert all(assignment[k]==q[k] for k in ['field','page','start','end','value'])
        current={q['value'] for q in e['assignments'] if q['role'].startswith(('CURRENT_','ADJUSTED_CURRENT_'))}
        text=norm(''.join(q['quote'] for q in e['page_text_quotes']))
        for field,value in e['field_level_ratios'].items():
            if value is None:continue
            if value=='0':
                if field=='bonus_per_share':assert re.search(r'不(?:送红股|送股)|不进行资本公积金转增股本和送股|送红股0股',text)
                elif field=='transfer_per_share':assert re.search(r'不(?:进行|以)?(?:资本)?公积(?:金)?转增股本|不转增',text)
                else:raise AssertionError('Unregistered zero cash review')
            else:
                assert value in current
                assert any(q['field']==field and q['value']==value and q['role'].startswith(('CURRENT_','ADJUSTED_CURRENT_')) for q in e['assignments'])
            verified_fields+=1
        if e['index']==69:
            assert '虚拟分派的现金红利' in text and '0.1250元' in text and '0.1264元' in text
            assert e['field_level_ratios']['gross_cash_per_share']=='0.1264'
        elif e['index']==113:
            assert '2024年中期已按每10股派发现金股利人民币2.46元' in text
            assert '2024年全年' in text and '6.08元' in text
            assert e['field_level_ratios']['gross_cash_per_share']=='0.362'
        elif e['index']==134:
            assert e['unresolved_gross_amount_conflict'] and e['field_level_ratios']['gross_cash_per_share'] is None
            assert '0.55988元' in text and '0.559889元' in text
        elif e['index']==188:assert '存在30元差异' in text and '第7位小数做舍位处理' in text
        elif e['index']==207:assert e['field_level_ratios']['bonus_per_share'] is None and '31,200股' in text
        elif e['index']==212:assert '56,609,710' in text and '56,609,697' in text
    assert checked==13 and verified_fields==19
    assert sum(e['unresolved_gross_amount_conflict'] for e in review['events'])==review['unresolved_gross_amount_events']==1
    return checked,verified_fields


def audit():
    spec=registered('6956a8b','research/asr_v25_entitlement_terms.json')
    contract=registered('5a63f6f','research/asr_v25_candidate_output_contract.json')
    review=registered('d9e650b','reports_v3/asr_v25/conflict_review.json')
    for group in [spec['frozen_sha256'],contract['source_sha256']]:
        for path,h in group.items():assert digest(ROOT/path)==h,path
    originals=load(spec['document_file']);actual=load('reports_v3/asr_v25/document_candidates.json')
    assert len(actual)==len(originals)==240 and [d['announcement_id'] for d in actual]==[d['announcement_id'] for d in originals]
    documents={d['announcement_id']:d for d in actual};pages_by_id={};quotes=0;tax_quotes=0;pdfs=0
    for d,original in zip(actual,originals):
        assert all(d[k]==original[k] for k in ['symbol','announcement_id','title'])
        assert d['primary_terms_reviewed'] is False
        if not original['download_ok']:
            assert d['status']=='FORMAT_FAILURE_RETAINED' and d['error']==original['error'];continue
        assert d['source_file']==original['file'] and d['source_sha256']==original['sha256']
        assert d['text_file']==original['text_file'] and d['text_sha256']==original['text_sha256']
        pages=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages];pages_by_id[d['announcement_id']]=pages;pdfs+=1
        assert pages==load(d['text_file'])['pages'] and len(pages)==original['pages']
        assert set(d['fields'])==set(d['candidates'])==set(FIELDS)
        for field,candidates in d['candidates'].items():
            for c in candidates:verify_candidate(field,c,pages);quotes+=1
            verify_state(d['fields'][field],candidates)
        for q in d['tax_allocation_excerpts']:
            assert q['primary_reviewed'] is False and q['quote']==pages[q['page']-1][q['start']:q['end']]
            assert re.search(r'扣税|补缴税款|暂不扣缴|税负|股票溢价|尾数|碎股',norm(q['quote']));tax_quotes+=1
        for flag in ['actual_cash_received_verified','actual_shares_allocated_verified','actual_tax_debit_verified']:assert d[flag] is False
        assert not any(k in d for k in ['economic_pnl_cny','announced_short_supplement_per_old_share','execution_orders','ledger'])
    assert pdfs==239
    events=load('reports_v3/asr_v25/event_candidates.json');old_events=load(spec['event_file']);date_review=load(spec['date_review'])['events']
    assert len(events)==len(old_events)==216
    field_counts={f:Counter() for f in FIELDS};keys=set()
    for e,old,card in zip(events,old_events,date_review):
        for k in ['symbol','record_date','ex_date','source_id','document_ids']:assert e[k]==old[k]
        assert e['index']==card['index'] and e['source_sha256']==documents[e['source_id']]['source_sha256']
        assert e['fields']==documents[e['source_id']]['fields']
        missing=[f for f,s in e['fields'].items() if s['status']=='UNKNOWN'];conflicts=[f for f,s in e['fields'].items() if s['status']=='CONFLICT_UNREVIEWED']
        assert e['missing_fields']==missing and e['conflicting_fields']==conflicts
        expected='CONFLICT_UNREVIEWED' if conflicts else 'INCOMPLETE_UNREVIEWED' if missing else 'CANDIDATES_ONLY_UNREVIEWED'
        assert e['status']==expected and e['primary_dates_verified'] is True
        assert e['primary_terms_reviewed'] is e['books_posted'] is e['full_strategy_replay_qualified'] is False
        keys.add((e['symbol'],e['ex_date']))
        for f in FIELDS:field_counts[f][e['fields'][f]['status']]+=1
    assert len(keys)==216
    with (ROOT/spec['target_file']).open(encoding='utf-8-sig',newline='') as f:targets=list(csv.DictReader(f))
    cases=load('reports_v3/asr_v25/cases.json');assert len(cases)==len(targets)==770 and sum(c['model']=='asr' for c in cases)==630
    for i,(case,target) in enumerate(zip(cases,targets)):
        assert all(case[k]==v for k,v in target.items()) and case['case_id']=='target_'+str(i)
        e=events[case['event_index']];assert (e['symbol'],e['ex_date'])==(target['symbol'],target['ex_date'])
        assert case['status']=='TERMS_CANDIDATES_ONLY' and case['primary_terms_reviewed'] is case['books_posted'] is False
        assert case['qualified_model_win_rate'] is None
        assert set(case)==set(target)|{'case_id','event_index','primary_terms_reviewed','status','books_posted','qualified_model_win_rate'}
    pack=load('reports_v3/asr_v25/conflict_visual_pack.json')
    assert {p['index'] for p in pack}=={e['index'] for e in events if e['conflicting_fields']}
    assert digest(PUB/'conflict_visual_pack.json')==review['visual_pack_sha256']
    reviewed_pages,verified_fields=verify_review(review,pack,documents,pages_by_id)
    summary=load('reports_v3/asr_v25/summary.json')
    assert summary['field_status']=={f:dict(c) for f,c in field_counts.items()}
    assert summary['event_status']==dict(Counter(e['status'] for e in events))
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['qualified_win_rate'] is None and summary['new_settlement_passes']==0
    assert summary['coverage_unchanged'] and digest(ROOT/spec['coverage_file'])==summary['coverage_sha256']
    assert summary['primary_terms_reviewed']==summary['original_overdue_batches_closed']==summary['network_requests']==0
    for flag in ['new_pnl_computed','strict_pit_complete','settlement_arithmetic_verification_performed','model_retrained']:assert summary[flag] is False
    assert summary['settlement_arithmetic_error_cny'] is None
    for path,h in summary['output_sha256'].items():assert digest(ROOT/path)==h
    assert not list(PUB.glob('*ledger*')) and not list(PUB.glob('*pnl*'))
    result=dict(status='PASS_CANDIDATE_AND_PARTIAL_REVIEW_AUDIT_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        events=216,targets=770,asr_targets=630,documents=240,pdfs_reextracted=pdfs,retained_format_failures=1,
        candidate_quotes_checked=quotes,tax_allocation_excerpts_checked=tax_quotes,frozen_files=len(spec['frozen_sha256']),
        additional_frozen_files=len(contract['source_sha256']),reviewed_conflict_events=7,reviewed_pages=reviewed_pages,
        partial_verified_ratio_fields=verified_fields,unresolved_gross_amount_events=1,full_primary_terms_reviewed=0,
        coverage_unchanged=True,new_settlement_passes=0,new_pnl_computed=False,qualified_win_rate=None,
        network_requests=0,external_review='NOT_USED_USER_REQUEST',settlement_arithmetic_error_cny=None,
        source_sha256={p.name:digest(p) for p in [Path(__file__),ROOT/'asr_entitlement_terms_v25.py']},
        evidence_sha256={str(p.relative_to(ROOT)):digest(p) for p in [PUB/'summary.json',PUB/'event_candidates.json',PUB/'document_candidates.json',PUB/'cases.json',PUB/'conflict_review.json']})
    (PUB/'evidence_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__=='__main__':
    try:audit()
    except Exception as exc:
        (PUB/('audit_failure_'+str(time.time_ns())+'.json')).write_text(json.dumps(dict(error=repr(exc),traceback=traceback.format_exc()),ensure_ascii=False)+'\n')
        raise
