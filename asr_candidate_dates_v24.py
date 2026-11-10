"""Unreviewed issuer/date candidates; no financial replay or automatic promotion."""
from collections import Counter
from datetime import date
import json
import re
import subprocess
import unicodedata

from asr_reference_ingest import ROOT, dump, sha
from asr_candidates_v24 import amended_spec, PUB

SOURCE_SPEC=ROOT/'research/asr_v24_date_source_schema.json'
SOURCE_COMMIT='9afceb3'
DATE=r'\d{4}(?:年|/|\.|-)\d{1,2}(?:月|/|\.|-)\d{1,2}日?'
RECORD=r'股权登记日(?:期)?[为是:]*('+DATE+r')'
EX=r'除(?:权(?:除息|\((?:除)?息\))?|息)日(?:期)?(?:(?:和|及)现金红利发放日)?[为是:]*('+DATE+r')'
TABLE=r'(?:股份|股票)类别股权登记日[^\d]{0,100}?A股('+DATE+r')[—一-]('+DATE+r')(?:(?:'+DATE+r')){1,2}'


def checked_sources():
    spec=amended_spec()
    raw=subprocess.check_output(['git','show',SOURCE_COMMIT+':'+str(SOURCE_SPEC.relative_to(ROOT))],cwd=ROOT)
    if SOURCE_SPEC.read_bytes()!=raw: raise ValueError('Changed date source/output contract')
    source=json.loads(raw)
    for name,digest in source['source_sha256'].items():
        if sha(ROOT/name)!=digest: raise ValueError('Changed date source: '+name)
    return spec,source


def compact(text):
    chars=[];positions=[]
    for index,char in enumerate(text):
        for normalized in unicodedata.normalize('NFKC',char):
            if not normalized.isspace():chars.append(normalized);positions.append(index)
    return ''.join(chars),positions


def iso(value):
    y,m,d=map(int,re.findall(r'\d+',value))
    return date(y,m,d).isoformat()


def parse_document(document,pages):
    record=[];ex=[];quotes=[];tables=[];identities=[]
    for page_number,text in enumerate(pages,1):
        clean,positions=compact(text)
        def quote(match,kind,**fields):
            row=dict(page=page_number,kind=kind,quote=text[positions[match.start()]:positions[match.end()-1]+1],**fields)
            quotes.append(row);return row
        for m in re.finditer(r'(?:证券代码|A股代码|股票代码)[：:]?(?:A股[：:]?)?(\d{6})',clean):
            if m.end()<len(clean) and clean[m.end()].isdigit() and positions[m.end()]==positions[m.end()-1]+1:continue
            identities.append(m[1]);quote(m,'issuer',code=m[1])
        for pattern,target,kind in [(RECORD,record,'record_date'),(EX,ex,'ex_date')]:
            for m in re.finditer(pattern,clean):
                try:value=iso(m[1])
                except ValueError:continue
                share_classes=list(re.finditer(r'([ABH])股',clean[max(0,m.start()-120):m.start()]))
                if share_classes and share_classes[-1][1] in ['B','H']:
                    quote(m,'excluded_other_share_class_'+kind,value=value,share_class=share_classes[-1][1]);continue
                target.append(value);quote(m,kind,value=value)
        for m in re.finditer(TABLE,clean):
            # An A-share row with four dates may contain a numeric last-trading date.
            if re.match(DATE,clean[m.end():]):continue
            try:dates=[iso(v) for v in m.groups()]
            except ValueError:continue
            record.append(dates[0]);ex.append(dates[1]);tables.append(dates)
            quote(m,'a_share_date_table',record_date=dates[0],ex_date=dates[1])
    records=sorted(set(record));exs=sorted(set(ex));codes=sorted(set(identities))
    issuer_ok=document['symbol'][2:] in codes
    paired=len(records)==1 and len(exs)==1 and records[0]<exs[0]
    return dict(announcement_id=document['announcement_id'],symbol=document['symbol'],source_file=document.get('file'),
        source_sha256=document.get('sha256'),title=document['title'],published_date=document['published_date'],
        issuer_codes=codes,issuer_candidate_matches=issuer_ok,record_date_candidates=records,ex_date_candidates=exs,
        pair_candidate=dict(record_date=records[0],ex_date=exs[0]) if paired else None,
        candidate_status='PAIRED_UNREVIEWED' if paired and issuer_ok else 'AMBIGUOUS_DATES' if len(records)>1 or len(exs)>1 else 'UNPARSED_OR_IDENTITY_MISSING',
        quotes=quotes,primary_reviewed=False,terms_primary_verified=False)


def source_role(title):
    if any(w in title for w in ['更正','取消','补充']):return 'CORRECTION_CHAIN'
    if any(w in title for w in ['调整','转股','回购','进展','股东权益变动']):return 'SUPPLEMENTARY'
    return 'IMPLEMENTATION' if '实施' in title else 'OTHER'


def parse_all():
    checked_sources()
    documents=json.loads((PUB/'documents_revised.json').read_text());parsed=[]
    for d in documents:
        if not d.get('download_ok'):
            parsed.append(dict(announcement_id=d['announcement_id'],symbol=d['symbol'],title=d['title'],candidate_status='FORMAT_FAILURE',
                error=d['error'],primary_reviewed=False,terms_primary_verified=False));continue
        row=parse_document(d,json.loads((ROOT/d['text_file']).read_text())['pages'])
        row['source_role']=source_role(d['title']);parsed.append(row)
    lookup={d['announcement_id']:d for d in parsed};events=[]
    for item in json.loads((PUB/'collection_revised.json').read_text()):
        candidates=[lookup[i] for i in item['document_ids']]
        implementations=[d for d in candidates if d.get('source_role') in ['IMPLEMENTATION','CORRECTION_CHAIN']]
        pairs={json.dumps(d['pair_candidate'],sort_keys=True) for d in implementations if d.get('pair_candidate') and d['issuer_candidate_matches']}
        pair=json.loads(next(iter(pairs))) if len(pairs)==1 else None
        expected=dict(record_date=item['record_date'],ex_date=item['ex_date'])
        status='CONSISTENT_PAIR_UNREVIEWED' if pair==expected else 'DIFFERENT_PAIR_UNREVIEWED' if pair else 'CONFLICTING_PAIRS' if len(pairs)>1 else 'NO_PAIRED_DOCUMENT'
        events.append(dict(symbol=item['symbol'],ex_date=item['ex_date'],expected_record_date=item['record_date'],
            candidate_status=status,pair_candidate=pair,document_ids=item['document_ids'],
            paired_document_ids=[d['announcement_id'] for d in implementations if d.get('pair_candidate')==pair and pair],
            all_documents_primary_reviewed=False,date_primary_verified=False,terms_primary_verified=False,
            blockers=['Unreviewed issuer/date/correction chain','Complete terms, allocation, cash/tax/fees and exits not verified']))
    dump(PUB/'parsed_documents.json',parsed);dump(PUB/'parsed_events.json',events)
    stats=dict(documents=len(parsed),document_status=dict(Counter(d['candidate_status'] for d in parsed)),
        events=len(events),event_status=dict(Counter(e['candidate_status'] for e in events)),primary_dates_passed=0,
        new_settlement_passes=0,new_pnl_computed=False,qualified_win_rate=None)
    dump(PUB/'parse_summary.json',stats);print(stats)
    return events,parsed


if __name__=='__main__':parse_all()
