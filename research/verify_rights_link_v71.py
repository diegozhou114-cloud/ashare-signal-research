"""Exhaustive independent source-pointer and date-association verification."""
from collections import Counter
from datetime import date,datetime,timezone
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read_csv(path):
    with (ROOT/path).open()as handle:return list(csv.DictReader(handle))


def nodes(value,pointer=''):
    if isinstance(value,list):
        for i,child in enumerate(value):yield from nodes(child,pointer+'/'+str(i))
    elif isinstance(value,dict):
        if 'symbol'in value:yield pointer,value
        for key,child in value.items():yield from nodes(child,pointer+'/'+key.replace('~','~0').replace('/','~1'))


def observed_fields(record,names):
    result=[]
    for prefix,parent in [('',record),('/fields',record.get('fields',{})),('/event',record.get('event',{}))]:
        if not isinstance(parent,dict):continue
        for name in names:
            if name in parent:
                value=parent[name]
                result.append(dict(path=prefix+'/'+name,value=value.get('value')if isinstance(value,dict)else value,original_field=value))
    return result


def sealed(path):
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(path)],cwd=ROOT,text=True).strip()
    assert commit and subprocess.check_output(['git','show',commit+':'+str(path)],cwd=ROOT)==(ROOT/path).read_bytes(),path
    return commit


def run(protocol):
    spec=json.loads((ROOT/protocol).read_text());registration=sealed(protocol)
    for path,digest in {**spec['input_sha256'],**spec['implementation_sha256']}.items():assert sha(path)==digest,path
    tests=json.loads((ROOT/spec['test_receipt']).read_text());sealed(spec['test_receipt'])
    assert tests['status']=='PASS'and tests['exit_code']==0 and tests['tests_run']==8 and tests['spec_sha256']==sha(protocol)
    assert tests['implementation_sha256']==spec['implementation_sha256']
    out=Path(spec['output']);publication=sealed(out/'summary.json')
    summary=json.loads((ROOT/out/'summary.json').read_text())
    for name,digest in summary['output_sha256'].items():assert sealed(out/name)==publication and sha(out/name)==digest
    targets=read_csv(spec['targets']);coverage=read_csv(out/'coverage.csv')
    links=json.loads((ROOT/out/'review_links.json').read_text())
    expected={};by_target={i:[]for i in range(len(targets))}
    for source in spec['sources']:
        payload=json.loads((ROOT/source['file']).read_text())
        for pointer,record in nodes(payload):
            if record.get('symbol')not in {t['symbol']for t in targets}:continue
            date_sets={name:{v['value']for v in observed_fields(record,[name])if v['value']not in(None,'')}for name in ['ex_date','record_date']}
            for values in date_sets.values():
                assert all(isinstance(v,str)and date.fromisoformat(v).isoformat()==v for v in values)
            for i,target in enumerate(targets):
                ex,rd=date_sets['ex_date'],date_sets['record_date']
                if record.get('symbol')!=target['symbol']or target['ex_date']not in ex:continue
                match=('SOURCE_EX_DATE_CONFLICT'if len(ex)>1 else 'SOURCE_RECORD_DATE_CONFLICT'if len(rd)>1 else
                       'EX_DATE_MATCH_TARGET_RECORD_UNKNOWN'if not target['record_date']else
                       'EX_DATE_MATCH_SOURCE_RECORD_UNKNOWN'if not rd else
                       'EXACT_EVENT_DATES_MATCH'if target['record_date']in rd else 'RECORD_DATE_CONFLICT')
                item=dict(target_index=i,catalog_row_index=target['catalog_row_index'],original_row_index=target['original_row_index'],
                    symbol=target['symbol'],target_record_date=target['record_date'],target_ex_date=target['ex_date'],
                    source_file=source['file'],source_sha256=source['sha256'],source_role=source['role'],json_pointer=pointer,
                    date_relation=match,field_observations={name:observed_fields(record,aliases)for name,aliases in spec['field_aliases'].items()},
                    original_record=record,recertified_primary_terms=False,actual_entitlement_verified=False)
                key=(i,source['file'],pointer);assert key not in expected;expected[key]=item;by_target[i].append(item)
    actual={(r['target_index'],r['source_file'],r['json_pointer']):r for r in links}
    assert len(actual)==len(links)and actual==expected
    assert len(targets)==len(coverage)==17 and len({r['original_row_index']for r in coverage})==15
    field_columns={'cash':'gross_cash_per_share','bonus':'bonus_per_share','transfer':'transfer_per_share',
        'pay_date':'cash_pay_date','share_listing':'new_share_listing_date','explicit_reference':'explicit_reference_price'}
    column_names={'cash':'existing_cash_field_observed','bonus':'existing_bonus_field_observed','transfer':'existing_transfer_field_observed',
        'pay_date':'existing_cash_pay_date_observed','share_listing':'existing_new_share_listing_observed','explicit_reference':'existing_explicit_reference_observed'}
    for i,(target,row)in enumerate(zip(targets,coverage)):
        assert all(row[k]==v for k,v in target.items())and row['target_index']==str(i)
        matches=by_target[i];exact=[r for r in matches if r['date_relation']=='EXACT_EVENT_DATES_MATCH'and r['source_role']=='EXISTING_REVIEW_RECORD']
        assert row['matched_record_count']==str(len(matches))and row['exact_date_review_records']==str(len(exact))
        assert row['date_conflict_records']==str(sum('CONFLICT'in r['date_relation']for r in matches))
        for name,field in field_columns.items():
            assert row[column_names[name]]==str(any(v['value']not in(None,'')for r in exact for v in r['field_observations'][field]))
        state='EXACT_DATE_REVIEW_RECORDS_AVAILABLE'if exact else 'PARTIAL_DATE_OR_CANDIDATE_RECORDS_ONLY'if matches else 'NO_MATCHING_REVIEW_RECORD'
        assert row['linkage_state']==state
        assert all(row[k]=='False'for k in ['actual_entitlement_verified','complete_period_rights_verified','identity_continuity_verified','account_replay_eligible'])
    assert summary['linked_records']==len(links)and summary['target_events']==17 and summary['target_legs']==15
    assert summary['linkage_state_counts']==dict(Counter(r['linkage_state']for r in coverage))
    assert summary['date_relation_counts']==dict(Counter(r['date_relation']for r in links))
    assert summary['exact_review_events_with_field']=={name:sum(r[column]=='True'for r in coverage)for name,column in column_names.items()}
    assert all(summary[k]==0 for k in ['new_http_requests','new_market_requests','new_fills','new_account_replays'])
    assert summary['qualified_win_rate']is None and summary['whole_history_net_metrics']is None
    changes=subprocess.check_output(['git','diff','--name-status',spec['preserve_base_commit']],cwd=ROOT,text=True).splitlines()
    assert all(line.startswith('A\t')for line in changes)
    assert sha('research/macos_sim_probe.swift')==spec['unrelated_swift_sha256']
    result=dict(status='PASS_EXHAUSTIVE_SOURCE_ASSOCIATIONS_ONLY_NO_NEW_RIGHTS_CERTIFICATION',registration_commit=registration,
        publication_commit=publication,verified_at=datetime.now(timezone.utc).isoformat(),source_files_scanned=len(spec['sources']),
        input_fingerprints_checked=len(spec['input_sha256']),target_events=17,target_legs=15,
        source_records_checked=len(links),date_relation_counts=summary['date_relation_counts'],
        exact_review_events_with_field=summary['exact_review_events_with_field'],new_tests_passed=8,old_tests_rerun=0,
        prior_tracked_files_preserved=True,new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,output_sha256={p.name:sha(p)for p in sorted((ROOT/out).iterdir())})
    with (ROOT/out/'verification.json').open('x')as handle:json.dump(result,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    run(sys.argv[1])
