"""Link every frozen corporate-action candidate to existing review records only."""
from collections import Counter
from datetime import date
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def walk(value, pointer=''):
    if isinstance(value,dict):
        if 'symbol' in value:
            yield pointer,value
        for key,child in value.items():
            yield from walk(child,pointer+'/'+key.replace('~','~0').replace('/','~1'))
    elif isinstance(value,list):
        for index,child in enumerate(value):
            yield from walk(child,pointer+'/'+str(index))


def fields(record, aliases):
    found = []
    scopes = [('',record),('/fields',record.get('fields',{})),('/event',record.get('event',{}))]
    for prefix,values in scopes:
        if not isinstance(values,dict): continue
        for name in aliases:
            if name not in values: continue
            raw = values[name]
            value = raw.get('value') if isinstance(raw,dict) else raw
            found.append(dict(path=prefix+'/'+name,value=value,original_field=raw))
    return found


def dates(record, name):
    result = set()
    for observation in fields(record,[name]):
        value = observation['value']
        if value in (None,''): continue
        if not isinstance(value,str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError('Noncanonical reviewed event date')
        result.add(value)
    return result


def relation(target,record):
    if record.get('symbol') != target['symbol']: return None
    ex = dates(record,'ex_date')
    if target['ex_date'] not in ex: return None
    if len(ex) != 1: return 'SOURCE_EX_DATE_CONFLICT'
    rd = dates(record,'record_date')
    if len(rd) > 1: return 'SOURCE_RECORD_DATE_CONFLICT'
    if not target['record_date']: return 'EX_DATE_MATCH_TARGET_RECORD_UNKNOWN'
    if not rd: return 'EX_DATE_MATCH_SOURCE_RECORD_UNKNOWN'
    return 'EXACT_EVENT_DATES_MATCH' if target['record_date'] in rd else 'RECORD_DATE_CONFLICT'


def run(spec_path):
    spec=json.loads((ROOT/spec_path).read_text())
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',spec_path],cwd=ROOT,text=True).strip()
    assert commit and subprocess.check_output(['git','show',commit+':'+spec_path],cwd=ROOT)==(ROOT/spec_path).read_bytes()
    for path,digest in {**spec['input_sha256'],**spec['implementation_sha256']}.items():
        assert sha(path)==digest,path
    tests=json.loads((ROOT/spec['test_receipt']).read_text())
    assert tests['status']=='PASS' and tests['spec_sha256']==sha(spec_path)
    with (ROOT/spec['targets']).open()as handle:targets=list(csv.DictReader(handle))
    assert len(targets)==17 and len({r['original_row_index']for r in targets})==15
    records=[]
    for source in spec['sources']:
        payload=json.loads((ROOT/source['file']).read_text())
        for pointer,record in walk(payload):
            if record.get('symbol') in {t['symbol']for t in targets}:
                records.append((source,pointer,record))
    links,coverage=[],[]
    for index,target in enumerate(targets):
        event_links=[]
        for source,pointer,record in records:
            match=relation(target,record)
            if match is None:continue
            observations={name:fields(record,aliases)for name,aliases in spec['field_aliases'].items()}
            link=dict(target_index=index,catalog_row_index=target['catalog_row_index'],
                original_row_index=target['original_row_index'],symbol=target['symbol'],
                target_record_date=target['record_date'],target_ex_date=target['ex_date'],
                source_file=source['file'],source_sha256=source['sha256'],source_role=source['role'],
                json_pointer=pointer,date_relation=match,field_observations=observations,
                original_record=record,recertified_primary_terms=False,actual_entitlement_verified=False)
            links.append(link);event_links.append(link)
        exact=[r for r in event_links if r['date_relation']=='EXACT_EVENT_DATES_MATCH' and r['source_role']=='EXISTING_REVIEW_RECORD']
        present=lambda name:any(v['value'] not in (None,'') for r in exact for v in r['field_observations'][name])
        coverage.append(dict(target_index=index,**target,matched_record_count=len(event_links),
            exact_date_review_records=len(exact),date_conflict_records=sum('CONFLICT'in r['date_relation']for r in event_links),
            existing_cash_field_observed=present('gross_cash_per_share'),
            existing_bonus_field_observed=present('bonus_per_share'),existing_transfer_field_observed=present('transfer_per_share'),
            existing_cash_pay_date_observed=present('cash_pay_date'),existing_new_share_listing_observed=present('new_share_listing_date'),
            existing_explicit_reference_observed=present('explicit_reference_price'),
            linkage_state='EXACT_DATE_REVIEW_RECORDS_AVAILABLE'if exact else 'PARTIAL_DATE_OR_CANDIDATE_RECORDS_ONLY'if event_links else 'NO_MATCHING_REVIEW_RECORD',
            complete_period_rights_verified=False,identity_continuity_verified=False,account_replay_eligible=False))
    out=ROOT/spec['output'];out.mkdir(parents=True,exist_ok=False)
    with (out/'review_links.json').open('x')as handle:
        json.dump(links,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    with (out/'coverage.csv').open('x',newline='')as handle:
        writer=csv.DictWriter(handle,fieldnames=list(coverage[0]),lineterminator='\n');writer.writeheader();writer.writerows(coverage)
    summary=dict(status='PAPER_ONLY_BLOCKED',registration_commit=commit,target_events=17,target_legs=15,
        review_files_scanned=len(spec['sources']),linked_records=len(links),
        linkage_state_counts=dict(Counter(r['linkage_state']for r in coverage)),
        date_relation_counts=dict(Counter(r['date_relation']for r in links)),
        exact_review_events_with_field={name:sum(bool(r[column])for r in coverage)for name,column in
            [('cash','existing_cash_field_observed'),('bonus','existing_bonus_field_observed'),
             ('transfer','existing_transfer_field_observed'),('pay_date','existing_cash_pay_date_observed'),
             ('share_listing','existing_new_share_listing_observed'),('explicit_reference','existing_explicit_reference_observed')]},
        linked_records_are_new_primary_certifications=False,unmatched_events_removed=False,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={p.name:sha(p)for p in sorted(out.iterdir())})
    with (out/'summary.json').open('x')as handle:
        json.dump(summary,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    run(sys.argv[1])
