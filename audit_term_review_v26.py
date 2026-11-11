"""Independent source, amount, clock and promotion audit; no review-generator imports."""
from collections import Counter
from datetime import date,datetime,timezone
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

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v26'
RATIOS=['gross_cash_per_share','bonus_per_share','transfer_per_share']
CLOCKS=['cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def load(path):return json.loads((ROOT/path).read_text())
def norm(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s))
def registered(commit,path):
    raw=subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)
    assert (ROOT/path).read_bytes()==raw,('registration changed',path)
    return json.loads(raw)


def span(q,documents):
    d=documents[q['announcement_id']];text=d['pages'][q['page']-1]['text']
    assert (q['source_file'],q['source_sha256'])==(d['source_file'],d['source_sha256'])
    assert 0<=q['start']<q['end']<=len(text) and text[q['start']:q['end']]==q['quote']
    return norm(q['quote'])


def source_quote(f,documents):
    parts=[span(q,documents) for q in f['evidence']]
    if f['method']=='CROSS_PAGE_EXPLICIT_PER_UNIT':
        assert len(parts)==2
        a,b=f['evidence'];assert a['announcement_id']==b['announcement_id'] and b['page']==a['page']+1
        pages=documents[a['announcement_id']]['pages']
        suffix=norm(pages[a['page']-1]['text'][a['end']:]);prefix=norm(pages[b['page']-1]['text'][:b['start']])
        assert not re.search(r'[\u4e00-\u9fffA-Za-z]',suffix)
        assert not re.search(r'[\u4e00-\u9fffA-Za-z]',prefix.replace('信息披露文件',''))
    return ''.join(parts)


def verify_ratio(name,f,documents):
    value=f['value']
    if f['status']=='UNKNOWN':
        assert value is None and f['evidence']==[] and f['reason'];return
    assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and value is not None and f['evidence']
    assert f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
    text=source_quote(f,documents);assert Decimal(value)>=0
    if f['method']=='EXPLICIT_NEGATIVE':
        assert value=='0' and f['unit_shares']==1 and f['literal_amount']=='0'
        assert name in RATIOS[1:]
        assert text==('不送红股' if name=='bonus_per_share' else '不以公积金转增股本')
        return
    assert f['method'] in ['EXPLICIT_PER_UNIT','CROSS_PAGE_EXPLICIT_PER_UNIT']
    if name=='gross_cash_per_share':
        assert '含税' in text and not any(v in text for v in ['美元','港币','港元','税后','扣税后'])
        match=re.search(r'每(10|1)?股(?:派(?:发)?(?:现金(?:红利|股息))?|现金(?:红利|股息))(?:人民币)?(\d+(?:\.\d+)?)元',text)
    else:
        assert name=='transfer_per_share' and '资本公积金' in text
        match=re.search(r'每(10|1)?股转增(\d+(?:\.\d+)?)股',text)
    assert match,('numeric clause',name,text)
    unit=int(match[1] or '1');literal=match[2]
    assert (f['unit_shares'],f['literal_amount'])==(unit,literal)
    assert Decimal(value)==Decimal(literal)/unit


def dates(text):
    return [date(*map(int,v)).isoformat() for v in re.findall(r'(\d{4})[年/.-](\d{1,2})[月/.-](\d{1,2})日?',text)]


def verify_clock(name,f,e,documents):
    if f['status']=='UNKNOWN':
        assert f['value'] is None and f['evidence']==[];return
    if f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
        assert name in CLOCKS[1:] and f['value'] is None
        assert all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
        assert ''.join(span(q,documents) for q in f['evidence'])=='不送红股不以公积金转增股本'
        return
    assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['method']=='EXPLICIT_SOURCE_CLAUSE'
    assert f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
    for q in f['evidence']:span(q,documents)
    raw=''.join(q['quote'] for q in f['evidence'])
    # Preserve the boundary between adjacent numeric date cells before whitespace removal.
    raw=re.sub(r'(?<=\d)\s+(?=\d{4}\s*[/年.-])','|',unicodedata.normalize('NFKC',raw))
    text=norm(raw)
    if '股份类别股权登记日' in text:
        assert 'A股' in text
        row=text.split('A股',1)[1].split('B股',1)[0];values=dates(row)
        assert values[:2]==[e['record_date'],e['ex_date']]
        if name=='cash_pay_date_announced':
            assert '现金红利发放日' in text and len(values) in [3,4];expected=values[-1]
        else:
            assert name=='first_trading_date_announced' and '上市日' in text and len(values) in [3,4];expected=values[2]
    else:
        if name=='share_credit_date_announced':
            assert '直接记入股东证券账户' in text
        elif name=='first_trading_date_announced':
            assert '起始交易日为' in text
        else:
            assert ('现金股息发放日为' in text or ('股息将于' in text or '现金红利将于' in text) and '直接划入其资金账户' in text)
        values=dates(text);expected=values[-1];assert len(values)==1 or name=='cash_pay_date_announced' and values[:2]==[e['record_date'],e['ex_date']]
    assert f['value']==expected


def verify_tax(e,documents):
    t=e['tax_terms'];assert t['account_tax_deduction_verified'] is False
    assert t['investor_scope']=='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    text=''.join(span(q,documents) for q in t['evidence'])
    if e['fields']['gross_cash_per_share']['value'] is None:
        assert t['initial_withholding_rate'] is t['final_rates'] is t['supplement_per_share_announced'] is None
        assert t['initial_withholding_basis']==t['final_rates_basis']=='UNKNOWN'
        if t['capital_transfer_tax_status']!='UNKNOWN':
            assert t['capital_transfer_tax_status']=='NO_TAX_EXPLICIT_ISSUER_STATEMENT' and '本次资本公积金转增股本不扣税' in text
        return
    gross=Decimal(e['fields']['gross_cash_per_share']['value'])
    assert t['capital_transfer_tax_status']=='UNKNOWN'
    supplements=re.findall(r'每10股补缴税款(\d+(?:\.\d+)?)元',text)
    if supplements:
        assert len(supplements)==2 and '先进先出' in text and '证券账户为单位' in text
        initial_match=re.search(r'先按每10股派(\d+(?:\.\d+)?)元',text);assert initial_match
        initial=(gross-Decimal(initial_match[1])/10)/gross
        actual={'one_month_inclusive':str(Decimal(supplements[0])/10),'over_one_month_through_one_year_inclusive':str(Decimal(supplements[1])/10),'over_one_year':'0'}
        assert t['supplement_per_share_announced']==actual
        rates={k:initial+Decimal(v)/gross for k,v in actual.items()}
        assert t['final_rates_basis']=='DERIVED_FROM_INITIAL_NET_PLUS_ANNOUNCED_SUPPLEMENT'
        if initial:
            assert t['initial_withholding_basis']=='DERIVED_FROM_GROSS_MINUS_INITIAL_NET'
        else:
            assert t['initial_withholding_basis']=='EXPLICIT_TEMPORARY_NO_WITHHOLDING_OR_GROSS_EQUALS_INITIAL_NET'
    else:
        assert t['supplement_per_share_announced'] is None
        if re.search(r'统一暂按5%税率代扣代缴',text):
            initial=Decimal('.05');long=Decimal('.05');assert t['initial_withholding_basis']=='EXPLICIT_ANNOUNCED_RATE'
            assert '实际税负为5%' in text
        else:
            initial=Decimal(0);long=Decimal(0)
            assert '暂不扣缴个人所得税' in text and '暂免征收个人所得税' in text
            assert t['initial_withholding_basis']=='EXPLICIT_TEMPORARY_NO_WITHHOLDING_OR_GROSS_EQUALS_INITIAL_NET'
        assert '实际税负为20%' in text and '实际税负为10%' in text
        rates={'one_month_inclusive':Decimal('.2'),'over_one_month_through_one_year_inclusive':Decimal('.1'),'over_one_year':long}
        assert t['final_rates_basis']=='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    assert Decimal(t['initial_withholding_rate'])==initial
    assert {k:Decimal(v) for k,v in t['final_rates'].items()}==rates


def verify_event(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id'])
    assert e['documents']==original['documents']
    documents={d['announcement_id']:d for d in original['documents']}
    for name in RATIOS:verify_ratio(name,e['fields'][name],documents)
    for name in CLOCKS:verify_clock(name,e['fields'][name],e,documents)
    verify_tax(e,documents)
    complete=(all(e['fields'][k]['value'] is not None for k in RATIOS)
              and all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
              and e['fields']['cash_pay_date_announced']['value'] is not None
              and all(e['fields'][k]['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for k in CLOCKS[1:])
              and e['tax_terms']['initial_withholding_rate'] is not None and e['tax_terms']['final_rates'] is not None)
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
        assert e[k] is False,k
    assert e['visual_reviewed'] is True
    for a in e['excluded_roles']:
        text=''.join(span(q,documents) for q in a['evidence']);assert a['value'] in text
        assert a['role'] in ['OTHER_SHARE_CLASS_USD','OTHER_SHARE_CLASS_HKD_PER10','VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND']
        if a['role']=='VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND':assert '计算' in text and a['value']!=e['fields']['gross_cash_per_share']['value']
        else:assert '美元' in text or '港币' in text
    for q in e['allocation_rounding_evidence']:span(q,documents)
    if e['index']==202:
        supplemental=documents['1202657915'];assert '2015年8月31日' in norm(supplemental['pages'][2]['text'])
        assert '2015年8月31日' in e['review_notes'] and '不擅改' in e['review_notes']
    return sum(len(f['evidence']) for f in e['fields'].values())+len(e['tax_terms']['evidence'])+sum(len(a['evidence']) for a in e['excluded_roles'])+len(e['allocation_rounding_evidence'])


def audit():
    spec=registered('8b16caf','research/asr_v26_term_review.json')
    contract=registered('aee4922','research/asr_v26_stage1_review_contract.json')
    for group in [spec['frozen_sha256'],contract['source_sha256']]:
        for p,h in group.items():assert sha(ROOT/p)==h,('changed frozen',p)
    assert (PUB/'stage1_source_review.json').read_bytes()==subprocess.check_output(['git','show','aee4922:reports_v3/asr_v26/stage1_source_review.json'],cwd=ROOT)
    frozen_events=load(spec['event_file']);original_docs={d['announcement_id']:d for d in load(spec['document_file'])}
    selected=[e['index'] for e in frozen_events if e['fields']['gross_cash_per_share']['status']=='UNKNOWN']
    assert selected==spec['stage1_event_indices'] and len(selected)==11
    assert [{k:e[k] for k in ['index','symbol','record_date','ex_date','source_id','document_ids']} for e in frozen_events]==spec['events']
    targets=load('reports_v3/asr_v25/cases.json');assert len(targets)==770
    pack=load('reports_v3/asr_v26/stage1_visual_pack.json');review=load('reports_v3/asr_v26/stage1_source_review.json')
    sheets=load('reports_v3/asr_v26/stage1_reading_sheets.json');count=0;quote_count=0
    assert [e['index'] for e in pack]==[e['index'] for e in review['events']]==selected
    for p,e in zip(pack,review['events']):
        original=frozen_events[p['index']];assert p['source_id']==original['source_id']
        assert [d['announcement_id'] for d in p['documents']]==original['document_ids']
        for d in p['documents']:
            od=original_docs[d['announcement_id']]
            for k in ['title','source_role','source_file','source_sha256']:assert d[k]==od[k]
            assert sha(ROOT/d['source_file'])==d['source_sha256']
            texts=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            assert texts==load(od['text_file'])['pages']
            pdf=pymupdf.open(ROOT/d['source_file']);assert len(pdf)==len(d['pages'])==len(texts)
            for n,page in enumerate(d['pages'],1):
                assert page['page']==n and page['text']==texts[n-1]
                assert hashlib.sha256(texts[n-1].encode()).hexdigest()==page['text_sha256']
                png=pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).tobytes('png')
                assert hashlib.sha256(png).hexdigest()==sha(ROOT/page['image_file'])==page['image_sha256'];count+=1
        quote_count+=verify_event(e,p)
        actual=[s for s in sheets if s['index']==e['index']];assert e['reading_sheets']==actual
        expected=[(d['announcement_id'],p['page']) for d in p['documents'] for p in d['pages']]
        assert [(p['announcement_id'],p['page']) for s in actual for p in s['pages']]==expected
    for s in sheets:
        images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
        w=max(i.width for i in images);h=max(i.height for i in images)
        canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
        for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
        buffer=io.BytesIO();canvas.save(buffer,format='PNG')
        assert hashlib.sha256(buffer.getvalue()).hexdigest()==sha(ROOT/s['image_file'])==s['image_sha256']
    assert review['visual_pack_sha256']==sha(PUB/'stage1_visual_pack.json') and review['reading_sheets_sha256']==sha(PUB/'stage1_reading_sheets.json')
    assert review['network_requests']==0 and review['qualified_win_rate'] is None and review['status']=='PAPER_ONLY_BLOCKED'
    assert review['full216_review_complete'] is False
    ratios={k:sum(e['fields'][k]['value'] is not None for e in review['events']) for k in RATIOS}
    output=dict(status='PASS_SOURCE_TERMS_STAGE1_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        total_scope_events=len(frozen_events),targets=770,stage1_events=11,documents=13,full_pages_reextracted_and_rendered=count,
        reading_sheets_reassembled=len(sheets),review_quotes_checked=quote_count,verified_ratio_fields=ratios,
        issuer_terms_complete=sum(e['issuer_terms_complete'] for e in review['events']),cash_still_unknown=3,
        actual_account_allocations_verified=0,new_settlement_passes=0,new_pnl_computed=False,qualified_win_rate=None,
        frozen_files=len(spec['frozen_sha256']),additional_frozen_files=len(contract['source_sha256']),
        coverage_unchanged=True,network_requests=0,external_review='NOT_USED_USER_REQUEST',
        settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,
        source_sha256={'audit_term_review_v26.py':sha(ROOT/'audit_term_review_v26.py')},
        evidence_sha256={p:sha(ROOT/p) for p in ['research/asr_v26_term_review.json','research/asr_v26_stage1_review_contract.json','reports_v3/asr_v26/stage1_source_review.json','reports_v3/asr_v26/stage1_visual_pack.json','reports_v3/asr_v26/stage1_reading_sheets.json']})
    return output


if __name__=='__main__':
    try:
        result=audit()
    except Exception:
        path=PUB/('audit_failure_'+str(time.time_ns())+'.json')
        path.write_text(json.dumps(dict(traceback=traceback.format_exc(),source_sha256=sha(Path(__file__))),ensure_ascii=False,indent=2)+'\n')
        raise
    output=PUB/'evidence_audit.json'
    if output.exists():raise ValueError('Do not overwrite completed audit receipt')
    output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(result)
