"""Field-level, unreviewed issuer terms; no settlement, training or promotion."""
from collections import Counter
from datetime import date
from decimal import Decimal
import json
import re
import subprocess

from asr_reference_ingest import ROOT,dump,sha
from asr_candidate_dates_v24 import compact,source_role

SPEC=ROOT/'research/asr_v25_entitlement_terms.json'
PUB=ROOT/'reports_v3/asr_v25'
REGISTRATION='6956a8b'
NUMBER=r'\d+(?:\.\d+)?'
PER=r'每(?P<unit>10|1)?股'
DATE=r'\d{4}(?:年|/|\.|-)\d{1,2}(?:月|/|\.|-)\d{1,2}日?'
FIELDS=['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced',
    'share_credit_date_announced','first_trading_date_announced']


def checked_spec():
    original=subprocess.check_output(['git','show',REGISTRATION+':'+str(SPEC.relative_to(ROOT))],cwd=ROOT)
    if SPEC.read_bytes()!=original:raise ValueError('Changed all216 terms registration')
    spec=json.loads(original)
    for path,digest in spec['frozen_sha256'].items():
        if sha(ROOT/path)!=digest:raise ValueError('Changed frozen term input: '+path)
    return spec


def value_state(candidates):
    values=sorted({c['value'] for c in candidates if c['eligible_candidate']})
    return dict(status='UNIQUE_UNREVIEWED' if len(values)==1 else 'CONFLICT_UNREVIEWED' if values else 'UNKNOWN',
        value=values[0] if len(values)==1 else None,values=values,primary_reviewed=False)


def parse_terms(document,pages):
    found={k:[] for k in FIELDS};tax=[];warnings=[]
    for number,raw in enumerate(pages,1):
        text,positions=compact(raw)
        def add(field,match,value,method,unit=None,literal=None,eligible=True,reason=None):
            start,end=match.span();left=max(0,start-110)
            prefix=text[left:start]
            prefix=prefix[max(prefix.rfind('。'),prefix.rfind('；'),prefix.rfind(';'))+1:]
            classes=list(re.finditer(r'([ABH])股',prefix))
            share_class=classes[-1][1] if classes else None
            foreign=share_class in ['B','H']
            # A complete clause applying to all shareholders resets preceding
            # B/H context; explicit nearby class-specific labels do not.
            if '向全体股东' in prefix and (not classes or prefix.rfind('向全体股东')>classes[-1].end()):foreign=False
            quote=raw[positions[start]:positions[end-1]+1]
            context_start=positions[max(0,start-100)];context_end=positions[min(len(text)-1,end+60)]+1
            item=dict(page=number,start=positions[start],end=positions[end-1]+1,quote=quote,
                context=raw[context_start:context_end],context_start=context_start,context_end=context_end,
                value=value,method=method,unit_shares=unit,literal_amount=literal,
                share_class_context=share_class,eligible_candidate=eligible and not foreign,
                exclusion_reason='OTHER_SHARE_CLASS_CONTEXT' if foreign else reason,primary_reviewed=False)
            found[field].append(item)
        patterns={
            'gross_cash_per_share':r'(?:扣税前|税前)?'+PER+r'(?:派(?:发|送)?(?:人民币)?(?:现金(?:股利|红利)?(?:人民币)?)?|现金红利(?:\((?:税前|扣税前|含税)\))?)(?:为)?(?P<amount>'+NUMBER+r')元(?:人民币)?(?:现金)?[。]?(?:\((?:含税|税前)\)?)?',
            'bonus_per_share':PER+r'(?:派送红股|送(?:红股|红|股)?)(?P<amount>'+NUMBER+r')股',
            'transfer_per_share':PER+r'(?:以资本公积(?:金)?|资本公积(?:金)?|公积金)?转增(?:股本|股份)?(?P<amount>'+NUMBER+r')股'}
        for field,pattern in patterns.items():
            for m in re.finditer(pattern,text):
                unit=int(m['unit'] or '1');literal=m['amount'];eligible=True;reason=None
                if field=='gross_cash_per_share':
                    # Without a local gross/including-tax marker, do not confuse
                    # a QFII net amount or supplemental tax with the dividend.
                    eligible=bool(re.search(r'含税|税前',m[0]))
                    if not eligible:reason='GROSS_VS_NET_NOT_EXPLICIT'
                value=format((Decimal(literal)/unit).normalize(),'f')
                add(field,m,value,'EXPLICIT_PER_UNIT',unit,literal,eligible,reason)
        compound=PER+r'(?:送(?:红股)?'+NUMBER+r'股)[、,，]派发现金(?P<amount>'+NUMBER+r')元\(含税'
        for m in re.finditer(compound,text):
            unit=int(m['unit'] or '1');literal=m['amount']
            add('gross_cash_per_share',m,format((Decimal(literal)/unit).normalize(),'f'),'SHARED_UNIT_COMPOUND_CLAUSE',unit,literal)
        zeros={
            'gross_cash_per_share':r'不(?:派发|派送|分配)现金(?:股利|红利)',
            'bonus_per_share':r'不(?:进行)?(?:派送红股|送红股|送股)',
            'transfer_per_share':r'(?:不(?:进行|实施|以)?(?:资本)?公积(?:金)?转增(?:股本)?|(?:资本)?公积(?:金)?不转增(?:股本)?)'}
        for field,pattern in zeros.items():
            for m in re.finditer(pattern,text):add(field,m,'0','EXPLICIT_NEGATIVE',1,'0')
        clocks={
            'cash_pay_date_announced':r'(?:现金(?:红利|股利|股息)(?:发放日|支付日)|派息日|现金红利将于)(?:期)?[为是:]*('+DATE+r')',
            'share_credit_date_announced':r'(?:所送\(?转\)?(?:的)?(?:无限售条件流通)?(?:红股|股份|股票|股)|本次(?:所)?转增(?:的)?(?:无限售条件流通)?股份)于('+DATE+r')(?:直接)?(?:记入|计入)',
            'first_trading_date_announced':r'(?:新增(?:无限售条件流通|可流通)?股份(?:的)?(?:可)?上市(?:流通)?日|本次(?:所)?(?:送\(?转\)?|转增)(?:的)?(?:无限售条件流通)?(?:股份|股)(?:的)?(?:上市流通日|上市日|起始交易日))(?:期)?[为是:]*('+DATE+r')'}
        for field,pattern in clocks.items():
            for m in re.finditer(pattern,text):
                try:y,month,day=map(int,re.findall(r'\d+',m[1]));value=date(y,month,day).isoformat()
                except ValueError:warnings.append(dict(page=number,kind='INVALID_CALENDAR_DATE',quote=m[0]));continue
                add(field,m,value,'EXPLICIT_DATE_CLAUSE')
        # Column order is retained explicitly; a numeric last-trading date is
        # never silently treated as the A-share ex-date/payment date.
        for m in re.finditer(r'(?:股份|股票)类别股权登记日[^\d]{0,180}?A股(?:'+DATE+r')[—一-](?:'+DATE+r')(?:(?:'+DATE+r')){1,2}',text):
            if re.match(DATE,text[m.end():]):continue
            header=m[0].split('A股',1)[0]
            original=raw[positions[m.start()]:positions[m.end()-1]+1]
            dates=re.findall(r'(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?',original)
            try:values=[date(*map(int,v)).isoformat() for v in dates]
            except ValueError:continue
            payment='现金红利发放日' in header
            listing='上市日' in header
            if payment and not listing and len(values)==3:add('cash_pay_date_announced',m,values[2],'A_SHARE_COLUMN_TABLE')
            if payment and listing and len(values)==4:
                add('first_trading_date_announced',m,values[2],'A_SHARE_COLUMN_TABLE')
                add('cash_pay_date_announced',m,values[3],'A_SHARE_COLUMN_TABLE')
        # Preserve whole original paragraphs and their investor context. No
        # arithmetic or taxpayer assignment is inferred from these excerpts.
        paragraphs=re.finditer(r'[^。；;]{0,650}(?:扣税|补缴税款|暂不扣缴|税负|股票溢价|尾数|碎股)[^。；;]{0,650}[。；;]?',text)
        for m in paragraphs:
            start,end=m.span();tax.append(dict(page=number,start=positions[start],end=positions[end-1]+1,
                quote=raw[positions[start]:positions[end-1]+1],primary_reviewed=False))
    return dict(announcement_id=document['announcement_id'],symbol=document['symbol'],title=document['title'],
        source_file=document['file'],source_sha256=document['sha256'],text_file=document['text_file'],text_sha256=document['text_sha256'],
        source_role=source_role(document['title']),candidates=found,fields={k:value_state(v) for k,v in found.items()},
        tax_allocation_excerpts=tax,warnings=warnings,primary_terms_reviewed=False,
        actual_cash_received_verified=False,actual_shares_allocated_verified=False,actual_tax_debit_verified=False)


def run():
    spec=checked_spec();PUB.mkdir(exist_ok=True)
    originals=json.loads((ROOT/spec['document_file']).read_text());documents=[]
    for d in originals:
        if d['download_ok']:
            documents.append(parse_terms(d,json.loads((ROOT/d['text_file']).read_text())['pages']))
        else:documents.append(dict(announcement_id=d['announcement_id'],symbol=d['symbol'],title=d['title'],
            status='FORMAT_FAILURE_RETAINED',error=d['error'],primary_terms_reviewed=False))
    by_id={d['announcement_id']:d for d in documents}
    review=json.loads((ROOT/spec['date_review']).read_text());collection=json.loads((ROOT/'reports_v3/asr_v24/collection_revised.json').read_text())
    events=[]
    for card,col in zip(review['events'],collection):
        assert (card['symbol'],card['ex_date'])==(col['symbol'],col['ex_date'])
        d=by_id[card['source_id']];states=d['fields'];missing=[k for k,v in states.items() if v['status']=='UNKNOWN']
        conflicts=[k for k,v in states.items() if v['status']=='CONFLICT_UNREVIEWED']
        events.append(dict(index=card['index'],symbol=card['symbol'],record_date=card['record_date'],ex_date=card['ex_date'],
            source_id=card['source_id'],source_sha256=d['source_sha256'],document_ids=col['document_ids'],
            fields=states,missing_fields=missing,conflicting_fields=conflicts,primary_dates_verified=True,primary_terms_reviewed=False,
            status='CONFLICT_UNREVIEWED' if conflicts else 'INCOMPLETE_UNREVIEWED' if missing else 'CANDIDATES_ONLY_UNREVIEWED',
            books_posted=False,full_strategy_replay_qualified=False))
    by_event={(e['symbol'],e['ex_date']):e for e in events}
    import csv
    with (ROOT/spec['target_file']).open(encoding='utf-8-sig',newline='') as f:targets=list(csv.DictReader(f))
    cases=[dict(target,case_id='target_'+str(i),event_index=by_event[(target['symbol'],target['ex_date'])]['index'],
        primary_terms_reviewed=False,status='TERMS_CANDIDATES_ONLY',books_posted=False,qualified_model_win_rate=None)
        for i,target in enumerate(targets)]
    assert len(events)==216 and len(cases)==770 and len(documents)==240
    dump(PUB/'document_candidates.json',documents);dump(PUB/'event_candidates.json',events);dump(PUB/'cases.json',cases)
    summary=dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',events=216,targets=770,asr_targets=630,
        documents=240,successful_source_pdfs=239,retained_format_failures=1,event_status=dict(Counter(e['status'] for e in events)),
        field_status={k:dict(Counter(e['fields'][k]['status'] for e in events)) for k in FIELDS},
        primary_terms_reviewed=0,coverage_unchanged=True,coverage_sha256=sha(ROOT/spec['coverage_file']),
        new_settlement_passes=0,new_pnl_computed=False,qualified_win_rate=None,strict_pit_complete=False,
        settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,model_retrained=False,
        original_overdue_batches_closed=0,network_requests=0,external_review='NOT_USED_USER_REQUEST',preregistration_commit=REGISTRATION,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'document_candidates.json',PUB/'event_candidates.json',PUB/'cases.json']})
    dump(PUB/'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2));return summary


if __name__=='__main__':run()
