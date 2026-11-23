"""Append-only repair: preserve literal Chinese angle-bracket titles in raw-page audit."""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import csv
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v73_cached_directory_leads.json'
TITLE_SPEC = 'research/asr_v73_literal_title_audit.json'


def sha(name):
    return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()


def js(name):
    return json.loads((ROOT/name).read_text())


def csv_rows(name):
    with (ROOT/name).open() as handle:
        return list(csv.DictReader(handle))


def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT).decode().strip()


def day_set(left, right):
    start, end = date.fromisoformat(left), date.fromisoformat(right)
    return {start+timedelta(days=i) for i in range((end-start).days+1)}


def spans(days):
    result = []
    for day in sorted(days):
        if result and date.fromisoformat(result[-1][1])+timedelta(days=1)==day:
            result[-1][1]=day.isoformat()
        else:
            result.append([day.isoformat(),day.isoformat()])
    return result


def records(obj, metadata):
    stack=[(obj,'',{})]
    while stack:
        value,pointer,context=stack.pop()
        if isinstance(value,list):
            stack.extend((item,pointer+'/'+str(i),context) for i,item in reversed(list(enumerate(value))))
        elif isinstance(value,dict):
            current=dict(context)
            current.update({k:str(value[k]) for k in ['symbol','announcement_id','url'] if value.get(k)})
            for file_key,hash_key in [('file','sha256'),('source_file','source_sha256'),
                                      ('effective_source_file','effective_source_sha256')]:
                if value.get(file_key) and value.get(hash_key):
                    yield dict(current,pointer=pointer,file_key=file_key,file=value[file_key],
                               sha256=value[hash_key],metadata_file=metadata)
            stack.extend((v,pointer+'/'+k.replace('~','~0').replace('/','~1'),current)
                         for k,v in reversed(list(value.items())))


def normalize_title(title):
    return html.unescape(re.sub(r'</?em(?:\s[^>]*)?>', '', title, flags=re.IGNORECASE))


def run():
    repair=js(TITLE_SPEC)
    for name,digest in repair['input_sha256'].items():
        assert sha(name)==digest,name
    repair_commit=git('log','-1','--format=%H','--',TITLE_SPEC)
    for name in [TITLE_SPEC,*repair['implementation_sha256']]:
        assert subprocess.check_output(['git','show',repair_commit+':'+name],cwd=ROOT)==(ROOT/name).read_bytes()
    extra=js(repair['test_receipt'])
    assert extra['status']=='PASS' and extra['new_tests']==2 and extra['exit_code']==0
    assert sha(extra['log_file'])==extra['log_sha256']
    assert 'Ran 2 tests' in (ROOT/extra['log_file']).read_text()
    spec=js(SPEC)
    for name,digest in spec['input_sha256'].items():
        assert sha(name)==digest,name
    registered=git('log','-1','--format=%H','--',SPEC)
    for name in [SPEC,*spec['implementation_sha256']]:
        original=subprocess.check_output(['git','show',registered+':'+name],cwd=ROOT)
        assert original==(ROOT/name).read_bytes(),name
    out=Path(spec['output'])
    published=git('log','-1','--format=%H','--',str(out/'summary.json'))
    subprocess.check_call(['git','merge-base','--is-ancestor',registered,published],cwd=ROOT)
    for name in ['coverage.csv','directory_leads.csv','cached_source_links.json','summary.json']:
        assert subprocess.check_output(['git','show',published+':'+str(out/name)],cwd=ROOT)==(ROOT/out/name).read_bytes()
    tests=js(spec['test_receipt'])
    assert tests['status']=='PASS' and tests['new_tests']==6 and tests['exit_code']==0
    assert sha(tests['log_file'])==tests['log_sha256']
    assert 'Ran 6 tests' in (ROOT/tests['log_file']).read_text()
    catalogs=[]; raw_pages=raw_rows=aliases=0
    for manifest in js(spec['directory_manifest']):
        catalog=js(manifest['file']);unique={};duplicate_count=0
        assert catalog['directory_complete'] is manifest['directory_complete'] is True
        assert all(catalog[k]==manifest[k] for k in ['symbol','query_start','query_end','total','scope'])
        page_numbers=[]
        for receipt in catalog['pages']:
            assert sha(receipt['file'])==receipt['sha256']
            query=receipt['data']; raw=js(receipt['file']);raw_pages+=1
            assert receipt['status']==200 and query['stock'].split(',')[0]==catalog['symbol'][2:]
            assert query['seDate']==catalog['query_start']+'~'+catalog['query_end']
            assert not query['searchkey'] and not query['category']
            assert raw['totalAnnouncement']==catalog['total']
            page_numbers.append(int(query['pageNum']))
            for row in raw.get('announcements') or []:
                raw_rows+=1
                assert row['secCode']==catalog['symbol'][2:]
                aid=str(row['announcementId'])
                if aid in unique:
                    assert row==unique[aid]
                    duplicate_count+=1
                else:
                    unique[aid]=row
        assert sorted(page_numbers)==list(range(1,(catalog['total']+29)//30+1))
        assert len(unique)+duplicate_count==catalog['total']
        assert duplicate_count==len(catalog['aliases'])==manifest['aliases']
        assert len(unique)==len(catalog['rows'])==manifest['unique_rows']
        for row in catalog['rows']:
            raw=unique[row['announcement_id']]
            published_date=datetime.fromtimestamp(raw['announcementTime']/1000,tz=ZoneInfo('Asia/Shanghai')).date().isoformat()
            title=normalize_title(raw['announcementTitle'])
            assert row['symbol']==catalog['symbol'] and row['exact_date'] in catalog['exact_dates']
            assert row['published_date']==published_date and row['announcement_time_ms']==raw['announcementTime']
            assert row['title']==title
            assert row['url']=='https://static.cninfo.com.cn/'+raw['adjunctUrl'].lstrip('/')
            assert catalog['query_start']<=published_date<=catalog['query_end']
        catalogs.append((manifest,catalog));aliases+=duplicate_count
    inventory=[]
    for name in spec['source_metadata']:
        inventory.extend(records(csv_rows(name) if name.endswith('.csv') else js(name),name))
    targets=csv_rows(spec['targets']);previous=csv_rows(spec['previous_coverage'])
    coverage=csv_rows(out/'coverage.csv');actual_leads=csv_rows(out/'directory_leads.csv')
    assert len(targets)==len(previous)==len(coverage)==17
    expected_leads=[];expected_links=[]
    for i,(target,row) in enumerate(zip(targets,coverage)):
        assert all(row[k]==v==previous[i][k] for k,v in target.items())
        assert row['target_index']==str(i) and row['source_review_state_v72']==previous[i]['source_review_state']
        ex=date.fromisoformat(target['ex_date'])
        left=(ex-timedelta(days=spec['window_before_calendar_days'])).isoformat()
        right=(ex+timedelta(days=spec['window_after_calendar_days'])).isoformat()
        assert row['window_start']==left and row['window_end']==right
        wanted=day_set(left,right);covered=set();same=0;matches=[]
        for manifest,catalog in catalogs:
            if manifest['symbol']!=target['symbol']:continue
            same+=1;covered|=wanted & day_set(manifest['query_start'],manifest['query_end'])
            for j,item in enumerate(catalog['rows']):
                if item['symbol']!=target['symbol'] or not left<=item['published_date']<=right:continue
                if re.search(spec['implementation_pattern'],item['title']):kind='IMPLEMENTATION_TITLE'
                elif re.search(spec['related_pattern'],item['title']):kind='RELATED_TITLE'
                else:continue
                matches.append(dict(target_index=i,directory_index=manifest['index'],directory_file=manifest['file'],
                    directory_row_index=j,lead_kind=kind,**item))
        expected_leads.extend({k:str(v) for k,v in item.items()} for item in matches)
        assert int(row['window_calendar_days'])==len(wanted) and int(row['same_issuer_directories'])==same
        assert int(row['covered_calendar_days'])==len(covered)
        assert json.loads(row['covered_intervals'])==spans(covered)
        assert json.loads(row['uncovered_intervals'])==spans(wanted-covered)
        assert row['full_window_directory_covered']==str(covered==wanted)
        assert row['candidate_ex_day_directory_covered']==str(ex in covered)
        aids=list(dict.fromkeys(r['announcement_id'] for r in matches));local=[]
        for aid in aids:
            variants=[m for m in matches if m['announcement_id']==aid]
            for source in inventory:
                if source.get('symbol') and source['symbol']!=target['symbol']:continue
                if source.get('announcement_id'):
                    if source['announcement_id']!=aid:continue
                elif not any(source.get('url') and source['url']==m['url'] for m in variants):continue
                path=ROOT/source['file']
                if not path.is_file() and not Path(source['file']).parent.parts:
                    path=(ROOT/source['metadata_file']).parent/source['file']
                resolved=str(path.relative_to(ROOT));actual=None
                if not path.is_file():state='FILE_MISSING'
                else:
                    actual=sha(resolved)
                    with path.open('rb') as handle:is_pdf=handle.read(5)==b'%PDF-'
                    state=('HASH_MISMATCH' if actual!=source['sha256'] else
                           'HASH_MATCHED_PDF_NOT_SOURCE_REVIEWED' if is_pdf else 'HASH_MATCHED_NON_PDF')
                local.append(dict(target_index=i,symbol=target['symbol'],announcement_id=aid,source=source,
                    resolved_file=resolved,actual_sha256=actual,state=state,source_issuer_verified=False,exact_event_verified=False))
        expected_links.extend(local)
        cached={l['announcement_id'] for l in local if l['state']=='HASH_MATCHED_PDF_NOT_SOURCE_REVIEWED'}
        assert int(row['title_lead_occurrences'])==len(matches) and int(row['unique_title_leads'])==len(aids)
        assert int(row['implementation_title_leads'])==len({m['announcement_id'] for m in matches if m['lead_kind']=='IMPLEMENTATION_TITLE'})
        assert int(row['leads_with_cached_pdf'])==len(cached)
        assert all(row[k]=='False' for k in ['exact_event_terms_newly_verified','complete_period_rights_verified','account_replay_eligible'])
    assert actual_leads==expected_leads
    assert js(out/'cached_source_links.json')==expected_links
    summary=js(out/'summary.json')
    expected=dict(status='OFFLINE_DIRECTORY_LEADS_ONLY',target_events=17,
        original_legs=len({t['original_row_index'] for t in targets}),directory_files=len(catalogs),
        directory_row_occurrences=sum(len(c['rows']) for _,c in catalogs),source_metadata_files=len(spec['source_metadata']),
        source_metadata_records=len(inventory),full_window_covered_candidates=sum(r['full_window_directory_covered']=='True' for r in coverage),
        candidate_ex_day_covered=sum(r['candidate_ex_day_directory_covered']=='True' for r in coverage),
        title_lead_occurrences=len(expected_leads),unique_target_announcement_pairs=len({(r['target_index'],r['announcement_id']) for r in expected_leads}),
        unique_announcements=len({r['announcement_id'] for r in expected_leads}),
        candidates_with_leads=[int(r['target_index']) for r in coverage if int(r['unique_title_leads'])],
        candidates_with_cached_pdf=[int(r['target_index']) for r in coverage if int(r['leads_with_cached_pdf'])],
        source_link_states=dict(Counter(r['state'] for r in expected_links)),complete_period_rights_verified=0,
        newly_verified_event_terms=0,new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={n:sha(out/n) for n in ['coverage.csv','directory_leads.csv','cached_source_links.json']})
    assert summary==expected
    changes=git('diff','--name-status',spec['preserve_base_commit']).splitlines()
    assert all(line.startswith('A\t') for line in changes)
    assert sha('research/macos_sim_probe.swift')==spec['unrelated_swift_sha256']
    receipt=dict(status='PASS',audited_at=datetime.now(timezone.utc).isoformat(),registration_commit=registered,
        publication_commit=published,input_files_checked=len(spec['input_sha256']),all_candidates_checked=17,
        raw_directory_pages_checked=raw_pages,raw_directory_rows_checked=raw_rows,duplicate_aliases_checked=aliases,
        all_lead_occurrences_checked=len(expected_leads),all_source_links_checked=len(expected_links),
        daily_set_interval_audit=True,literal_chinese_titles_preserved=True,repair_registration_commit=repair_commit,
        prior_boundary_tests_verified=6,old_tests_rerun=0,new_tests=8,new_http_requests=0,new_market_requests=0,
        new_fills=0,new_account_replays=0,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha('research/verify_rights_titles_v73.py'),summary_sha256=sha(out/'summary.json'))
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(receipt,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__=='__main__':
    run()
