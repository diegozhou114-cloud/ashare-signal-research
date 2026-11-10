"""Independent raw-source/coverage audit. Does not import the date parser/builder."""
from collections import Counter
import csv
from datetime import date, datetime, timezone
import hashlib
import html
import json
import math
from pathlib import Path
import re
import subprocess
import time
import unicodedata
from zoneinfo import ZoneInfo

from pypdf import PdfReader
import pymupdf

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v24'
KEYS=['account','batch_id','symbol','ex_date']


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads((ROOT/path).read_text())
def csv_rows(path):
    with (ROOT/path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def key(row):return tuple(row[k] for k in KEYS)
def norm(text):return re.sub(r'\s+','',unicodedata.normalize('NFKC',text))


def committed(commit,path):
    raw=subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)
    assert (ROOT/path).read_bytes()==raw,('changed registration',path)
    return json.loads(raw)


def rebuild_directory(event,receipts,http,org_id,budget):
    """Reconstruct pagination, IDs and exact aliases from original HTTP bodies."""
    rows=[];seen={};aliases=[];total=None;raw_count=0
    for number,receipt in enumerate(receipts,1):
        assert receipt['page']==number and digest(ROOT/receipt['file'])==receipt['sha256']
        request=http[receipt['file']];payload=request['query']['data']
        assert request['ok'] and request['method']=='POST' and request['url']=='https://www.cninfo.com.cn/new/hisAnnouncement/query'
        expected=dict(pageNum=str(number),pageSize=str(budget['page_size']),column='szse',tabName='fulltext',plate='',
            stock=event['symbol'][2:]+','+org_id,searchkey='',secid='',category='',trade='',
            seDate=event['query_start']+'~'+event['query_end'],sortName='time',sortType='asc',isHLtitle='true')
        assert payload==expected,('request identity',event['symbol'],number)
        value=load(receipt['file']);reported=value['totalAnnouncement'];items=value.get('announcements') or []
        assert type(reported) is int and reported>=0 and (total is None or reported==total)
        total=reported;assert total==receipt['total'] and len(items)==receipt['raw_rows']<=budget['page_size']
        for index,raw in enumerate(items):
            raw_count+=1
            stamp=datetime.fromtimestamp(raw['announcementTime']/1000,tz=timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
            assert raw['secCode']==event['symbol'][2:] and event['query_start']<=stamp<=event['query_end']
            aid=str(raw['announcementId']);position=dict(page=number,row=index,file=receipt['file'],sha256=receipt['sha256'])
            if aid in seen:
                original,first=seen[aid];assert raw==original,('conflicting alias',aid)
                aliases.append(dict(announcement_id=aid,first=first,alias=position,all_raw_fields_equal=True,
                    canonical_raw_sha256=hashlib.sha256(json.dumps(raw,ensure_ascii=False,sort_keys=True).encode()).hexdigest()))
                continue
            seen[aid]=(raw,position);adjunct=raw['adjunctUrl']
            assert isinstance(adjunct,str) and adjunct.lstrip('/').startswith('finalpage/')
            rows.append(dict(symbol=event['symbol'],announcement_id=aid,published_date=stamp,
                title=html.unescape(re.sub('<[^>]+>','',raw['announcementTitle'])),
                url='https://static.cninfo.com.cn/'+adjunct.lstrip('/'),query_receipt_file=receipt['file'],query_receipt_sha256=receipt['sha256']))
    assert total is not None and raw_count==total and len(receipts)==max(1,math.ceil(total/budget['page_size']))
    assert len(receipts)<=budget['max_pages_per_query'] and len(rows)+len(aliases)==raw_count
    return rows,aliases


def dates_in(text):
    # Preserve whitespace between numeric table cells; removing it merges day8
    # with the next year2025 and can fabricate day82.
    pattern=r'(\d{4})\s*[年/.-]\s*(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*日?'
    return [date(*map(int,m)).isoformat() for m in re.findall(pattern,unicodedata.normalize('NFKC',text))]


def split_ex_date(source_id,start,continuation):
    if source_id=='1202465401':
        # The original second page starts with its isolated page-number2.
        assert re.match(r'^\s*2\s*\n',continuation)
        continuation=re.sub(r'^\s*2\s*\n','',continuation,count=1)
    clause=start.split('除权除息日',1)[1]+continuation
    values=dates_in(clause);assert len(values)==1
    return values[0]


def verify_card(card,pages):
    """Validate reviewed field-specific quotations, with independent date reading."""
    assert card['visual_reviewed'] and card['date_primary_verified'] and card['issuer_primary_verified']
    assert card['record_date']<card['ex_date'] and not card['render_errors']
    assert card['reviewed_scope']==['issuer_code','A_share_record_date','A_share_ex_date']
    for flag in ['terms_primary_verified','account_allocation_verified','account_cash_tax_verified','full_strategy_replay_qualified']:
        assert card[flag] is False
    record=[];ex=[];issuer=[];split=[]
    for q in card['quotes']:
        assert q['quote'] and q['quote'] in pages[q['page']-1],('quote/page',card['index'],q['kind'])
        text=norm(q['quote']);kind=q['kind']
        if kind=='issuer':
            assert re.search(r'(?:证券代码|股票代码|A股代码)[:：]?(?:A股[:：]?)?'+card['symbol'][2:],text)
            issuer.append(card['symbol'][2:])
        elif kind=='a_share_date_table':
            assert re.search(r'(?:股份|股票)类别股权登记日最后交易日?除权',text) and re.search(r'A股\d{4}[年/.-]',text)
            assert re.search(r'A股\d{4}[年/.-]\d{1,2}[月/.-]\d{1,2}日?[—一-]',text)
            ds=dates_in(q['quote']);assert len(ds) in [3,4];record.append(ds[0]);ex.append(ds[1])
        elif kind=='record_date':
            assert '股权登记日' in text and len(dates_in(q['quote']))==1
            record+=dates_in(q['quote']);assert q['value']==record[-1]
        elif kind in ['ex_date','manual_common_ex_date']:
            assert re.search(r'除(?:权|息)',text) and len(dates_in(q['quote']))==1
            ex+=dates_in(q['quote']);assert q['value']==ex[-1]
        elif kind in ['manual_split_ex_date_start','manual_split_ex_date_continuation']:split.append(q)
        else:raise AssertionError(('unknown quote kind',kind))
    if split:
        assert card['source_id'] in ['1202465401','62538546'] and [q['page'] for q in split]==[1,2]
        assert '除权除息日' in norm(split[0]['quote'])
        ex.append(split_ex_date(card['source_id'],split[0]['quote'],split[1]['quote']))
    if card['source_id']=='1200961812':
        text=norm(pages[0]);assert 'A股股权登记日' in text and 'B股股权登记日' in text
        assert '2015年5月14日' in text and ex==['2015-05-12'] and record==['2015-05-11']
    assert issuer and set(record)=={card['record_date']} and set(ex)=={card['ex_date']},('reviewed dates',card['index'],record,ex)
    return len(card['quotes'])


def verify_coverage(base,coverage,targets,cases,review_events):
    assert len(base)==len(coverage)==2038 and [key(r) for r in base]==[key(r) for r in coverage]
    assert len({key(r) for r in base})==2038 and len(targets)==len(cases)==770
    selected={key(t) for t in targets};assert len(selected)==770
    all_asr={key(r) for r in base if r['model']=='asr' and r['state']=='PROVIDER_CANDIDATE_ONLY'}
    assert len(all_asr)==630 and all_asr=={key(t) for t in targets if t['model']=='asr'}
    assert selected=={key(r) for r in base if (r['symbol'],r['ex_date']) in review_events}
    previous={key(r):r for r in base};current={key(r):r for r in coverage};clocks=Counter()
    mutable={'state','date_primary_verified','evidence_group','current_reasons_json','current_refs_json','history_json'}
    blockers=['COMPLETE_ENTITLEMENT_TERMS_UNVERIFIED','ACCOUNT_ALLOCATION_CASH_TAX_FEES_UNVERIFIED',
        'COMPLETE_PIT_EXIT_AND_STRATEGY_REPLAY_UNVERIFIED']
    for i,(target,case) in enumerate(zip(targets,cases)):
        k=key(target);before=previous[k];after=current[k];assert before==target
        e=review_events[(target['symbol'],target['ex_date'])]
        assert case['case_id']=='target_'+str(i) and case['source_id']==e['source_id']
        for col in before:
            if col not in mutable:assert after[col]==before[col]
        for col in target:
            if col not in ['state','date_primary_verified','account_allocation_verified','account_cash_tax_verified','full_strategy_replay_qualified']:
                assert case[col]==target[col]
        assert after['state']==case['state']=='PRIMARY_DATES_ONLY' and after['date_primary_verified']=='True'
        assert after['evidence_group']=='primary_dates_only' and case['date_primary_verified'] is True
        assert case['record_date']==e['record_date'] and case['source_file']==e['source_file'] and case['source_sha256']==e['source_sha256']
        pub=e['published_date'];entry=target['entry_date']
        relation='AFTER_ENTRY_DATE' if pub>entry else 'BEFORE_ENTRY_DATE' if pub<entry else 'SAME_DATE_CLOCK_UNKNOWN'
        assert case['published_date']==pub and case['publication_entry_relation']==relation;clocks[relation]+=1
        for flag in ['strict_pit_complete','terms_primary_verified','account_allocation_verified','account_cash_tax_verified','full_strategy_replay_qualified','books_posted']:
            assert case[flag] is False
        assert not any(c in case for c in ['snapshots','receipts','execution_orders','economic_pnl_cny','conditional_economic_pnl_cny'])
        h=dict(version=24,artifact='reports_v3/asr_v24/cases.json',case_id=case['case_id'],mode='dates_only',
            state='PRIMARY_DATES_ONLY',original_status='DATE_PRIMARY_VERIFIED',reason=blockers[0])
        assert json.loads(after['history_json'])==json.loads(before['history_json'])+[h]
        assert json.loads(after['current_refs_json'])==[h['artifact']+'#'+case['case_id']]
        assert json.loads(after['current_reasons_json'])==case['blockers']==blockers
        assert case['review_ref']=='reports_v3/asr_v24/date_review.json#events/'+str(e['index'])
    untouched=[k for k in previous if k not in selected]
    assert len(untouched)==1268 and all(previous[k]==current[k] for k in untouched)
    return dict(clocks)


def audit():
    spec=committed('c131e8d','research/asr_v24_asr_candidate_batch.json')
    amend=committed('267ae96','research/asr_v24_source_discovery_amendment.json')
    contract=committed('9afceb3','research/asr_v24_date_source_schema.json')
    review=committed('b3e7b1c','reports_v3/asr_v24/date_review.json')
    for group in [spec['frozen_sha256'],amend['initial_sha256'],amend['original_input_sha256'],contract['source_sha256']]:
        for path,h in group.items():assert digest(ROOT/path)==h,path
    budget=spec['collection'];http=load('reports_v3/asr_v24/http_manifest.json');by_file={};attempts=Counter()
    assert len(http)==575<=budget['maximum_requests']
    for r in http:
        request=json.dumps([r['method'],r['url'],r['query']],sort_keys=True);attempts[request]+=1
        assert r['attempt']==attempts[request]<=budget['attempts']
        if 'file' in r:
            assert digest(ROOT/r['file'])==r['sha256'] and (ROOT/r['file']).stat().st_size==r['bytes']
            by_file[r['file']]=r
    for r in load('reports_v3/asr_v24/cache_reuse.json'):
        assert digest(ROOT/r['file'])==r['sha256']
        cached=by_file[r['file']]
        assert all(cached[k]==r[k] for k in ['method','url','query','sha256']) and cached['ok']
    orgs={r['code']:r['orgId'] for r in load(spec['stock_map_file'])['stockList']}
    collection=load('reports_v3/asr_v24/collection_revised.json');event_rows=csv_rows(spec['event_file'])
    assert len(collection)==len(event_rows)==216
    documents=load('reports_v3/asr_v24/documents_revised.json');docs={d['announcement_id']:d for d in documents}
    assert len(documents)==len(docs)==240
    all_ids=set();aliases=0;directory_rows=0
    subjects=budget['title_subjects']+amend['title_subject_additions'];actions=budget['title_actions']+amend['title_action_additions']
    for e,fixed in zip(collection,event_rows):
        assert all(e[k]==v for k,v in fixed.items())
        rows,alias=rebuild_directory(e,e['query_receipts'],by_file,orgs[e['symbol'][2:]],budget)
        assert e['query_ok'] and rows==e['announcements'] and alias==e['directory_aliases']
        selected=[r for r in rows if any(s in r['title'] for s in subjects) and any(a in r['title'] for a in actions)]
        assert [r['announcement_id'] for r in selected]==e['document_ids'] and len(selected)==e['selected_document_count']
        for r in selected:
            d=docs[r['announcement_id']];assert all(d[k]==r[k] for k in ['symbol','url','published_date','title'])
        all_ids.update(e['document_ids']);aliases+=len(alias);directory_rows+=len(rows)+len(alias)
    assert all_ids==set(docs) and aliases==6
    texts={};pdfs=0
    for aid,d in docs.items():
        if not d['download_ok']:continue
        assert digest(ROOT/d['file'])==d['sha256'] and (ROOT/d['file']).read_bytes().startswith(b'%PDF')
        assert digest(ROOT/d['text_file'])==d['text_sha256']
        pdf=PdfReader(ROOT/d['file']);pages=[p.extract_text() or '' for p in pdf.pages]
        extracted=load(d['text_file']);assert extracted['pages']==pages and extracted['source_sha256']==d['sha256']
        assert len(pages)==d['pages']>0
        matches=[r for r in http if r['ok'] and r['method']=='GET' and r['url']==d['url'] and r.get('sha256')==d['sha256']]
        assert matches;pdfs+=1;texts[aid]=pages
    assert pdfs==239<=budget['max_documents']
    pack=load('reports_v3/asr_v24/visual_pack.json');chain_pack=load('reports_v3/asr_v24/chain_visual_pack.json')
    assert digest(PUB/'visual_pack.json')==review['visual_pack_sha256'] and digest(PUB/'chain_visual_pack.json')==review['chain_pack_sha256']
    assert len(review['events'])==len(pack['cards'])==216 and len(review['reviewed_sheets'])==len(pack['sheets'])==36
    reviewed_indices=[];rendered={};quotes=0
    for sheet,original in zip(review['reviewed_sheets'],pack['sheets']):
        assert sheet==dict(original,visual_reviewed=True) and digest(ROOT/sheet['file'])==sheet['sha256']
        reviewed_indices+=sheet['card_indices']
    assert reviewed_indices==list(range(216))
    events={}
    for card,original in zip(review['events'],pack['cards']):
        assert card['index']==len(events) and card['method'] in ['PARSED_PAIR','MANUAL_LAYOUT_CANDIDATE']
        assert card['sheet_index']==card['index']//6
        for field in original:
            if field!='visual_reviewed':assert card[field]==original[field]
        d=docs[card['source_id']];assert d['download_ok']
        assert all(card[k]==d[v] for k,v in [('source_file','file'),('source_sha256','sha256'),('published_date','published_date'),('symbol','symbol')])
        assert digest(ROOT/card['card_file'])==card['card_sha256'];quotes+=verify_card(card,texts[card['source_id']])
        for p in card['full_pages']:
            assert p['source_file']==d['file'] and p['source_sha256']==d['sha256']
            rendered[(card['source_id'],p['page'])]=(p,1.5)
        events[(card['symbol'],card['ex_date'])]=card
    assert len(events)==216 and {(e['symbol'],e['ex_date']) for e in collection}==set(events)
    assert {c['index'] for c in review['events'] if c['method']=='MANUAL_LAYOUT_CANDIDATE'}=={49,161,170}
    assert len(review['chains'])==len(chain_pack)==5
    for c,p in zip(review['chains'],chain_pack):
        for k,v in p.items():
            if k!='visual_reviewed':assert c[k]==v
        assert c['visual_reviewed'] and digest(ROOT/c['sheet_file'])==c['sheet_sha256']
        aid=c['announcement_id'];d=docs[aid];assert c['source_file']==d['file'] and c['source_sha256']==d['sha256']
        for q in c['page_text_quotes']:assert q['quote']==texts[aid][q['page']-1];quotes+=1
        for page in c['pages']:rendered[(aid,page['page'])]=(page,1.2)
    chain_text={c['announcement_id']:norm(''.join(q['quote'] for q in c['page_text_quotes'])) for c in review['chains']}
    assert '以上更正不改变公司2019年年度权益分派的实施' in chain_text['1208019389']
    assert all(v in chain_text['1208019389'] for v in ['0.90元','0.45元','现更正如下','沪港通'])
    assert '股份变动性质:减持' in chain_text['1201095216'] and '简式权益变动报告书' in chain_text['1201112949']
    assert '股权登记日为2026年5月27日' in chain_text['1225466697'] and '年5月28日' in chain_text['1225466697']
    assert '具体日期将在权益分派实施公告中明确' in chain_text['1223625448']
    for (aid,number),(p,scale) in rendered.items():
        assert digest(ROOT/p['file'])==p['sha256']
        pdf=pymupdf.open(ROOT/docs[aid]['file'])
        pixels=pdf[number-1].get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False).tobytes('png')
        assert hashlib.sha256(pixels).hexdigest()==p['sha256'],('render/source mismatch',aid,number)
    bad=review['non_pdf'];assert bad['executed'] is False and bad['download_ok'] is False
    assert digest(ROOT/bad['file'])==bad['sha256'] and (ROOT/bad['file']).read_bytes().decode(bad['encoding'])==bad['text']
    assert bad['text'].startswith('var affiches=') and '仅供参考，请查阅当日公告全文' in bad['text']
    assert bad['status']=='FORMAT_FAILURE_RETAINED' and not docs[bad['announcement_id']]['download_ok']
    assert bad['alternative_primary_pdf_id']==events[('sh601800','2014-07-02')]['source_id']=='1200008177'
    base=csv_rows('reports_v3/asr_v23/coverage.csv');coverage=csv_rows('reports_v3/asr_v24/coverage.csv')
    cases=load('reports_v3/asr_v24/cases.json');targets=csv_rows(spec['target_file'])
    clocks=verify_coverage(base,coverage,targets,cases,events)
    summary=load('reports_v3/asr_v24/summary.json');outcomes=load('reports_v3/asr_v24/events.json')
    assert len(outcomes)==216 and len({(o['symbol'],o['ex_date']) for o in outcomes})==216
    for out in outcomes:
        e=events[(out['symbol'],out['ex_date'])];col=next(c for c in collection if c['symbol']==out['symbol'] and c['ex_date']==out['ex_date'])
        assert out['record_date']==e['record_date'] and out['source_id']==e['source_id'] and out['document_ids']==col['document_ids']
        assert out['status']=='PRIMARY_DATES_ONLY' and out['date_primary_verified'] is True
        assert out['all_documents_primary_reviewed'] is out['terms_primary_verified'] is out['strict_pit_complete'] is False
    assert summary['coverage']['state_counts']==dict(Counter(r['state'] for r in coverage),PRIMARY_ACTION_NOT_REPLAYED_V11=0)
    assert summary['publication_entry_counts']==clocks and summary['source_history_references']==1117
    for model,value in summary['coverage_by_model'].items():
        group=[r for r in coverage if r['model']==model]
        assert value['associations']==len(group) and value['distinct_events']==len({(r['symbol'],r['ex_date']) for r in group})
        assert value['state_counts']=={s:sum(r['state']==s for r in group) for s in summary['coverage']['state_counts']}
        assert value['primary_date_associations']==sum(r['date_primary_verified']=='True' for r in group)
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['qualified_win_rate'] is None and summary['new_settlement_passes']==0
    assert summary['settlement_arithmetic_error_cny'] is None and summary['original_overdue_batches_closed']==0
    for flag in ['new_pnl_computed','win_rate_improvement_proven','model_retrained','new_market_backtest','complete_event_coverage',
        'strict_pit_complete','live_trading_approved','settlement_arithmetic_verification_performed']:assert summary[flag] is False
    assert summary['coverage']['state_counts']['LOCAL_REFERENCE_SCENARIO_PASS']==6 and summary['coverage']['passed_events']==24
    for path,h in summary['output_sha256'].items():assert digest(ROOT/path)==h
    assert not list(PUB.glob('*ledger*')) and not list(PUB.glob('*pnl*'))
    result=dict(status='PASS_PRIMARY_DATE_AUDIT_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        frozen_files=len(spec['frozen_sha256']),frozen_source_files=len(contract['source_sha256']),
        targets=770,asr_targets=630,events=216,coverage_rows_checked=2038,untouched_coverage_rows=1268,
        raw_directory_rows=directory_rows,exact_alias_rows=aliases,documents=240,successful_pdfs=239,retained_format_failures=1,
        quotes_checked=quotes,reviewed_context_sheets=36,reviewed_chain_pages=10,source_renders_recomputed=len(rendered),
        publication_entry_counts=clocks,preserved_reference_scenarios=6,new_settlement_passes=0,new_pnl_computed=False,
        qualified_win_rate=None,settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,
        network_requests=575,audit_network_requests=0,external_review='NOT_USED_USER_REQUEST',
        source_sha256={p.name:digest(p) for p in [Path(__file__),ROOT/'asr_candidate_coverage_v24.py']},
        evidence_sha256={str(p.relative_to(ROOT)):digest(p) for p in [PUB/'date_review.json',PUB/'summary.json',PUB/'cases.json',PUB/'events.json',PUB/'coverage.csv']})
    (PUB/'evidence_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__=='__main__':
    try:audit()
    except Exception as exc:
        (PUB/('audit_failure_'+str(time.time_ns())+'.json')).write_text(json.dumps(dict(error=repr(exc)),ensure_ascii=False)+'\n')
        raise
