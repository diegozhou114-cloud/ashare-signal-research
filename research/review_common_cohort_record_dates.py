"""Read exact A-share record dates from the registered issuer PDFs."""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import re
import subprocess
import sys
import unicodedata

import pandas as pd
from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write

PRINTED_DATE = (r'(?:19|20)\d{2}(?:年\d{1,2}月\d{1,2}日|'
                r'[/.-]\d{1,2}[/.-]\d{1,2}(?=$|\D|(?:19|20)\d{2}[/.-]))')
EX_ROLE = r'除权除息日|除权\(息\)日|除权日|除息日'
PAIRS = [
    re.compile(r'股权登记日最后交易日(?:'+EX_ROLE+r')'
               r'(?:新增无限售条件流通股份上市日|现金红利发放日)*'
               r'A股(?P<record>'+PRINTED_DATE+r')[—–-](?P<ex>'+PRINTED_DATE+r')'),
    re.compile(r'股权登记日(?:为)?[:：]?(?P<record>'+PRINTED_DATE+r')'
               r'[,，;；。]?\(?A股\)?(?:(?:股票)?(?:'+EX_ROLE+r'))(?:为)?[:：]?(?P<ex>'+PRINTED_DATE+r')'),
    re.compile(r'股权登记日(?:为)?[:：]?(?P<record>'+PRINTED_DATE+r')'
               r'[,，;；。]?(?:(?:股票)?(?:'+EX_ROLE+r'))(?:为)?[:：]?(?P<ex>'+PRINTED_DATE+r')'),
]
OBJECT_SCOPE = re.compile(r'(?:本次)?(?:权益)?分派对象为[:：]?(?:截止|截至)(?P<day>'+PRINTED_DATE+r')下午'
                          r'(?:深圳|上海)证券交易所收市后')
CORRECTIONS = ('更正','修订','补充公告','取消分派','调整股权登记')
TOPICS = ('分派','利润分配','分红','送转','除息','除权','股权登记日')


def iso(printed):
    return date(*[int(token) for token in re.findall(r'\d+',printed)]).isoformat()


def page_text(raw):
    offsets = []
    normalized = []
    for position,char in enumerate(raw):
        for atom in unicodedata.normalize('NFKC',char):
            if not atom.isspace():
                offsets.append(position)
                normalized.append(atom)
    return ''.join(normalized), offsets


def evidence(raw, offsets, page, found):
    start,end=offsets[found.start()],offsets[found.end()-1]+1
    return dict(page=page,start=start,end=end,quote=raw[start:end])


def dates_from_pdf(file, symbol):
    pages=[page.extract_text() or '' for page in PdfReader(ROOT/file).pages]
    if not pages:
        return None, {}, set()
    identity, dates, scopes=None,defaultdict(list),set()
    for number,raw in enumerate(pages,1):
        normalized,offsets=page_text(raw)
        if number==1:
            match=re.search(r'(?:证券|股票)代码:?'+symbol[2:]+r'(?!\d)',normalized)
            if match:
                identity=evidence(raw,offsets,number,match)
        for pattern in PAIRS:
            for match in pattern.finditer(normalized):
                record,ex=(iso(match[group]) for group in ('record','ex'))
                span=evidence(raw,offsets,number,match)
                if span not in dates[(record,ex)]:
                    dates[(record,ex)].append(span)
        for match in OBJECT_SCOPE.finditer(normalized):
            scopes.add(iso(match['day']))
    return identity,dates,scopes


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Changed registered date review')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed date evidence: '+name)
    collection=read(spec['pdf_receipt'])
    pdf_plan=read(spec['pdf_protocol'])
    assert collection['protocol_sha256']==sha(spec['pdf_protocol'])
    responses={row['announcement_id']:row for row in collection['results']}
    sessions=set(pd.read_csv(ROOT/spec['trading_calendar'],usecols=['date']).date)
    outcomes=[]
    for doc in pdf_plan['documents']:
        result=responses[doc['announcement_id']]
        assert result['url']==doc['url']
        file=result['response']['file'] if result['ok'] else None
        identity, pairs, scopes=None,{},set()
        parse_error=None
        if file:
            assert sha(file)==result['response']['sha256']
            try:
                identity,pairs,scopes=dates_from_pdf(file,doc['symbol'])
            except ValueError as error:
                parse_error=str(error)
        for event in doc['candidate_events']:
            catalog=read(event['catalog'])
            assert sha(event['catalog'])==event['catalog_sha256']
            assert catalog['directory_complete'] and catalog['symbol']==doc['symbol']==event['symbol']
            row,=[r for r in catalog['rows'] if r['announcement_id']==doc['announcement_id']]
            assert (row['published_date'],row['url'])==(doc['published_date'],doc['url'])
            relevant=[(k,v) for k,v in pairs.items() if k[1]==event['ex_date']]
            reason=None
            if file is None:
                reason='ORIGINAL_UNAVAILABLE'
            elif parse_error:
                reason='UNREADABLE_PRINTED_DATE'
            elif identity is None:
                reason='NO_PRINTED_SECURITY_CODE'
            elif len(relevant)!=1:
                reason='NO_UNAMBIGUOUS_RECORD_AND_EX_DATE_PAIR'
            else:
                (record,ex),refs=relevant[0]
                changed=[item['announcement_id'] for item in catalog['rows']
                    if item['published_date']>=doc['published_date']
                    and any(w in item['title'] for w in CORRECTIONS)
                    and any(w in item['title'] for w in TOPICS)]
                if changed:
                    reason='POTENTIAL_RELEVANT_CORRECTION'
                elif scopes and scopes!={record}:
                    reason='CONFLICTING_ENTITLEMENT_SCOPE_DATE'
                elif not (doc['published_date']<=record<ex and record in sessions and ex in sessions):
                    reason='SOURCE_DATES_OUTSIDE_PUBLICATION_OR_CALENDAR_SCOPE'
            outcomes.append(dict(symbol=doc['symbol'],event_key=doc['symbol']+':'+event['ex_date'],
                ex_date=event['ex_date'],announcement_id=doc['announcement_id'],source_file=file,
                source_sha256=result['response']['sha256'] if file else None,announcement_date=doc['published_date'],
                title=doc['title'],catalog_file=event['catalog'],catalog_sha256=event['catalog_sha256'],
                passed=reason is None,reason=reason,
                record_date=record if reason is None else None,date_spans=refs if reason is None else [],
                printed_scope_dates=sorted(scopes),identity=identity,parse_error=parse_error))
    by_event=defaultdict(list)
    for row in outcomes:
        if row['passed']:
            by_event[row['event_key']].append(row)
    accepted=[rows[0] for rows in by_event.values() if len(rows)==1]
    ambiguous=sorted(name for name,rows in by_event.items() if len(rows)!=1)
    output=ROOT/spec['output']
    output.parent.mkdir(parents=True,exist_ok=False)
    write(output,dict(status='PASS_OFFLINE_ISSUER_RECORD_DATE_REVIEW',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        verified_date_events=accepted,ambiguous_source_events=ambiguous,
        document_event_outcomes=outcomes,counts=dict(Counter(row['reason'] or 'PASSED' for row in outcomes)),
        complete_terms_inferred=False,qualified_win_rate=None))
    print(len(accepted),'verified record dates',len(outcomes),'document/event pairs')


if __name__=='__main__':
    run(sys.argv[1])
