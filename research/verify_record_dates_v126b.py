"""Independent inventory, PDF/date, supersession and A-share scope verification."""
from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FALSE_FIELDS = ('complete_terms_verified','account_credit_verified',
    'fractional_allocation_verified','new_share_tax_age_verified',
    'pit_identity_verified','future_event_completeness_verified','broker_reconciled')


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact(text):
    # Page numbers are furniture, including when a sentence spans two pages.
    text = re.sub(r'(?m)^\s*(?:\d+|第\s*\d+\s*页\s*/?\s*共\s*\d+\s*页)\s*$','',text)
    return re.sub(r'\s','',text)


def selection(spec):
    gaps = pd.read_csv(ROOT / spec['interruption_queue']).fillna('')
    gaps = gaps[gaps.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date','symbol'])
    assert len(gaps) == spec['expected_record_date_gaps'] == 345
    leads = []
    for file in spec['metadata_files']:
        for n,doc in enumerate(read(file)):
            if not doc.get('symbol') or not doc.get('published_date'): continue
            if not re.search(spec['implementation_title_pattern'],doc.get('title','')): continue
            for gap in gaps[gaps.symbol.eq(doc['symbol'])].to_dict('records'):
                if abs((date.fromisoformat(doc['published_date'])-date.fromisoformat(gap['date'])).days) > spec['window_calendar_days']: continue
                path = doc.get('source_file') or doc.get('file')
                digest = doc.get('source_sha256') or doc.get('sha256')
                valid = bool(path and (ROOT / path).is_file() and digest and sha(path) == digest)
                leads.append(dict(gap_date=gap['date'],symbol=doc['symbol'],announcement_id=str(doc['announcement_id']),
                    published_date=doc['published_date'],title=doc['title'],metadata_file=file,metadata_row=n,
                    source_file=path,source_sha256=digest,local_hash_verified=valid,issuer_record_date_verified=False))
    leads.sort(key=lambda r:(r['gap_date'],r['symbol'],r['announcement_id'],r['metadata_file'],r['metadata_row']))
    keys = sorted({(r['gap_date'],r['symbol']) for r in leads if r['local_hash_verified']})
    chosen = keys[:spec['review_gap_keys_limit']]
    documents = {}
    for r in leads:
        if not r['local_hash_verified'] or (r['gap_date'],r['symbol']) not in chosen: continue
        key = r['symbol'],r['announcement_id'],r['source_sha256']
        d = documents.setdefault(key,{k:r[k] for k in ('symbol','announcement_id','published_date','title','source_file','source_sha256')} |
            dict(gap_dates=[],metadata_bindings=[]))
        if r['gap_date'] not in d['gap_dates']: d['gap_dates'].append(r['gap_date'])
        d['metadata_bindings'].append(dict(file=r['metadata_file'],row=r['metadata_row']))
    selected = sorted(documents.values(),key=lambda r:(min(r['gap_dates']),r['symbol'],r['announcement_id']))
    assert leads == read(spec['output_directory'] + '/all_metadata_leads.json')
    assert selected == read(spec['output_directory'] + '/review_documents.json')
    assert len(leads) == 224 and len(keys) == 99 and len(chosen) == 20 and len(selected) == 27
    return selected,chosen


def quote_text(fragments,pages):
    assert fragments
    assert [(q['page'],q['start']) for q in fragments] == sorted({(q['page'],q['start']) for q in fragments})
    result = ''
    for q in fragments:
        assert type(q['page']) is type(q['start']) is type(q['end']) is int
        text = pages[q['page']-1]
        assert 0 <= q['start'] < q['end'] <= len(text)
        assert text[q['start']:q['end']] == q['quote']
        result += compact(q['quote'])
    return result


def date_values(text,field,table,a_share):
    if table:
        header = '股份类别股权登记日最后交易日除权（息）日'
        tail = ('新增无限售条件流通股份上市日' if table == 'shares' else '') + '现金红利发放日Ａ股'
        day = r'(\d{4})/(\d{1,2})/(\d{1,2})'
        pattern = re.escape(header+tail) + day + '－' + day + day * (2 if table == 'shares' else 1)
        values = []
        for m in re.finditer(pattern,text):
            offset = 0 if field == 'record_date' else 3
            values.append(date(*map(int,m.groups()[offset:offset+3])).isoformat())
        return set(values)
    label = ('A股股权登记日' if a_share else '股权登记日') if field == 'record_date' else r'(?:除权(?:除息|[（(]息[）)]|[（(]除息[）)])日|除息日)'
    return {date(*map(int,m.groups())).isoformat() for m in re.finditer(label+r'(?:为)?[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日',text)}


def facts_check(bundle,selected,chosen,parsed):
    docs = bundle['documents']; assert len(docs) == len(selected)
    for fact,meta in zip(docs,selected,strict=True):
        assert {k:fact[k] for k in meta} == meta
        pages = parsed[meta['announcement_id']]; full = ''.join(compact(t) for t in pages)
        assert fact['symbol'][2:] in re.findall(r'(?:证券|股票)代码[:：]?(\d{6})',compact(pages[0]))
        assert fact['market_scope'] == 'A_SHARE' and all(fact[k] is False for k in FALSE_FIELDS)
        aid = fact['announcement_id']
        role = ('DATE_REVISION_NOTICE' if aid == '1200870751' else
            'SUPERSEDED_DATE_IMPLEMENTATION' if aid == '1200831188' else
            'CONTEXT_ONLY_NO_NAMED_A_SHARE_DATES' if aid == '1201127605' else
            'SAME_EVENT_SUBSEQUENT_CONFIRMATION' if '调整' in meta['title'] else 'PRIMARY_IMPLEMENTATION')
        assert fact['source_role'] == role and fact['adopted_for_event'] is (role == 'PRIMARY_IMPLEMENTATION')
        if role in ('DATE_REVISION_NOTICE','CONTEXT_ONLY_NO_NAMED_A_SHARE_DATES'):
            assert fact['contextual_date_quotes'] == {} and 'record_date' not in fact and 'ex_date' not in fact
            assert fact['record_date_primary_verified'] is fact['ex_date_primary_verified'] is False
            context = quote_text(fact['context_quotes'],pages)
            if role == 'DATE_REVISION_NOTICE':
                assert fact['revises_announcement_id'] == '1200831188' and fact['replacement_announcement_id'] == '1200889742'
                assert '公司研究确定修正本次权益分派的实施日期。' in context
                assert '更改后的实施日期详见随后另行公告更新版的《2014年年度权益分派实施公告》。' in context
            else: assert '鉴于公司2014年度权益分派方案已于2015年6月9日实施完毕' in context
            continue
        table = 'cash' if aid == '1203473826' else 'shares' if aid == '1203546059' else None
        a_share = fact['symbol'] in ('sh600623','sz000055')
        for field in ('record_date','ex_date'):
            assert date_values(full,field,table,a_share) == {fact[field]},(aid,field,'conflicting/missing dates')
            for proof in fact['contextual_date_quotes'][field]:
                assert date_values(quote_text(proof['fragments'],pages),field,table,a_share) == {fact[field]}
            assert fact['contextual_date_quotes'][field]
        assert fact['record_date'] < fact['ex_date']
        assert fact['event_key'] == fact['symbol'] + ':' + fact['ex_date']
        assert fact['record_date_primary_verified'] is fact['ex_date_primary_verified'] is (role != 'SUPERSEDED_DATE_IMPLEMENTATION')
        if role == 'PRIMARY_IMPLEMENTATION': assert fact['ex_date'] in fact['gap_dates']
        if aid == '1202657915': assert '2015年8月31日' in quote_text(fact['context_quotes'],pages)
    expected = []
    for p in docs:
        if not p['adopted_for_event']: continue
        confirmations = [d for d in docs if d['source_role'] == 'SAME_EVENT_SUBSEQUENT_CONFIRMATION' and d['event_key'] == p['event_key']]
        assert all((d['record_date'],d['ex_date']) == (p['record_date'],p['ex_date']) for d in confirmations)
        expected.append({k:p[k] for k in ('event_key','symbol','record_date','ex_date')} |
            dict(primary_announcement_id=p['announcement_id'],confirmation_announcement_ids=[d['announcement_id'] for d in confirmations],
                record_date_primary_verified=True,ex_date_primary_verified=True,complete_terms_verified=False))
    assert bundle['events'] == sorted(expected,key=lambda r:r['event_key'])
    assert len(expected) == len({e['event_key'] for e in expected}) == 20
    assert sorted((e['ex_date'],e['symbol']) for e in expected) == chosen


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    inventory = read(spec['inventory_protocol'])
    for p,digest in {**inventory['frozen_sha256'],**spec['frozen_sha256']}.items(): assert sha(p) == digest,p
    selected,chosen = selection(inventory)
    manifest,receipt,bundle = read(spec['page_manifest']),read(spec['visual_receipt']),read(spec['source_facts'])
    assert receipt['page_manifest_sha256'] == sha(spec['page_manifest'])
    assert [d['document'] for d in manifest['documents']] == selected
    parsed,pages_count,sheets_count = {},0,0
    for entry,reviewed in zip(manifest['documents'],receipt['documents'],strict=True):
        meta = entry['document']; assert sha(meta['source_file']) == meta['source_sha256']
        assert {k:reviewed[k] for k in ('announcement_id','source_file','source_sha256')} == {k:meta[k] for k in ('announcement_id','source_file','source_sha256')}
        texts = [p.extract_text() or '' for p in PdfReader(ROOT / meta['source_file']).pages]
        assert len(texts) == len(entry['pages']) == len(reviewed['pages'])
        for text,p,review in zip(texts,entry['pages'],reviewed['pages'],strict=True):
            assert (ROOT / p['text_file']).read_bytes() == text.encode()
            assert sha(p['text_file']) == p['text_sha256'] and sha(p['visual_file']) == p['visual_sha256']
            assert p['visually_reviewed'] is False and review == dict(p,visually_reviewed=True)
        assert reviewed['reading_sheets'] == entry['reading_sheets']
        assert [n for s in entry['reading_sheets'] for n in s['pages']] == list(range(1,len(texts)+1))
        for s in entry['reading_sheets']: assert sha(s['file']) == s['sha256']
        parsed[meta['announcement_id']] = texts
        pages_count += len(texts); sheets_count += len(entry['reading_sheets'])
    assert pages_count == receipt['reviewed_pages'] == 72 and sheets_count == receipt['reviewed_sheets'] == 28
    assert len(selected) == receipt['reviewed_documents'] == 27
    facts_check(bundle,selected,chosen,parsed)
    controls = []
    for field,value in [('symbol','sh000000'),('record_date','2015-04-27'),('published_date','2015-04-01'),
                        ('source_role','SAME_EVENT_SUBSEQUENT_CONFIRMATION'),('metadata_bindings',[])]:
        changed = deepcopy(bundle);changed['documents'][0][field] = value;controls.append((field,changed))
    for field in FALSE_FIELDS:
        changed = deepcopy(bundle);changed['documents'][0][field] = True;controls.append(('false_upgrade_' + field,changed))
    for field,value in [('quote','伪造引文'),('start',0),
                        ('page',1 if bundle['documents'][0]['contextual_date_quotes']['record_date'][0]['fragments'][0]['page'] != 1 else 2)]:
        changed = deepcopy(bundle);changed['documents'][0]['contextual_date_quotes']['record_date'][0]['fragments'][0][field] = value
        assert changed != bundle, ('ineffective negative control',field)
        controls.append(('wrong_quote_' + field,changed))
    for aid,field,value in [('1200831188','adopted_for_event',True),('1201072065','record_date','2015-06-09'),
                          ('1202352740','record_date','2016-06-12'),('1203473826','record_date','2017-05-12'),
                          ('1203546059','ex_date','2017-06-01')]:
        changed = deepcopy(bundle);next(d for d in changed['documents'] if d['announcement_id'] == aid)[field] = value
        controls.append((aid + '_' + field,changed))
    changed = deepcopy(bundle);changed['events'].append(deepcopy(changed['events'][0]));controls.append(('duplicate_event',changed))
    for name,changed in controls:
        try: facts_check(changed,selected,chosen,parsed)
        except (AssertionError,KeyError,ValueError): continue
        raise AssertionError('Accepted negative control: ' + name)
    result = dict(status='PASS_V126B_345_GAP_INVENTORY_27_PDFS_72_PAGES_20_PRIMARY_DATE_EVENTS',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),auditor_sha256=sha(__file__),
        all_record_gaps_checked=345,gaps_with_local_leads=99,selected_gap_keys=20,source_documents=27,
        source_pages=72,reading_sheets=28,verified_date_events=bundle['events'],
        source_facts_sha256=sha(spec['source_facts']),visual_receipt_sha256=sha(spec['visual_receipt']),
        superseded_implementations_excluded=1,date_revision_notices=1,confirmations_not_extra_events=4,
        context_only_documents=1,negative_controls_rejected=[name for name,value in controls],
        imports_producer_or_executor=False,date_only_certification=True,complete_terms_certified=0,
        new_http_requests=0,new_account_replays=0,new_model_fits=0,qualified_win_rate=None,model_promoted=False)
    with (ROOT / spec['output']).open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print({k:v for k,v in result.items() if k != 'verified_date_events'})


if __name__ == '__main__': run(sys.argv[1])
