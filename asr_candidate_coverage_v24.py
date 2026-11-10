"""Apply reviewed dates to the fixed coverage population; never replay money."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timezone
import json
import subprocess

from asr_reference_ingest import ROOT, dump, sha
from asr_candidate_dates_v24 import checked_sources, PUB

KEYS=['account','batch_id','symbol','ex_date']
REVIEW_COMMIT='b3e7b1c'
REVIEW_FILE='reports_v3/asr_v24/date_review.json'
BLOCKERS=['COMPLETE_ENTITLEMENT_TERMS_UNVERIFIED','ACCOUNT_ALLOCATION_CASH_TAX_FEES_UNVERIFIED',
    'COMPLETE_PIT_EXIT_AND_STRATEGY_REPLAY_UNVERIFIED']


def rows(path):
    with (ROOT/path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def identity(row):return tuple(row[k] for k in KEYS)


def publication_relation(published,entry):
    return 'BEFORE_ENTRY_DATE' if published<entry else 'AFTER_ENTRY_DATE' if published>entry else 'SAME_DATE_CLOCK_UNKNOWN'


def checked_review():
    checked_sources()
    raw=subprocess.check_output(['git','show',REVIEW_COMMIT+':'+REVIEW_FILE],cwd=ROOT)
    if raw!=(ROOT/REVIEW_FILE).read_bytes():raise ValueError('Changed fixed visual review')
    review=json.loads(raw)
    if len(review['events'])!=216 or not all(e['visual_reviewed'] and e['date_primary_verified'] for e in review['events']):
        raise ValueError('Incomplete date review')
    return review


def build():
    review=checked_review();events={(e['symbol'],e['ex_date']):e for e in review['events']}
    base=rows('reports_v3/asr_v23/coverage.csv');targets=rows('research/asr_v24_candidate_targets.csv')
    selected={identity(t):t for t in targets}
    if len(base)!=2038 or len(selected)!=770 or len(events)!=216:raise ValueError('Changed coverage population')
    if sum(t['model']=='asr' for t in targets)!=630:raise ValueError('Changed asr population')
    cases=[];case_by_key={}
    for index,target in enumerate(targets):
        e=events[(target['symbol'],target['ex_date'])]
        if e['record_date']!=target['record_date']:raise ValueError('Primary/provider date disagreement')
        case=dict(target,case_id='target_'+str(index),state='PRIMARY_DATES_ONLY',date_primary_verified=True,
            source_id=e['source_id'],source_file=e['source_file'],source_sha256=e['source_sha256'],
            published_date=e['published_date'],publication_entry_relation=publication_relation(e['published_date'],target['entry_date']),
            strict_pit_complete=False,terms_primary_verified=False,account_allocation_verified=False,
            account_cash_tax_verified=False,full_strategy_replay_qualified=False,books_posted=False,
            blockers=BLOCKERS,review_ref=REVIEW_FILE+'#events/'+str(e['index']))
        cases.append(case);case_by_key[identity(target)]=case
    coverage=deepcopy(base)
    for row in coverage:
        key=identity(row)
        if key not in selected:continue
        if row!=selected[key] or row['state']!='PROVIDER_CANDIDATE_ONLY':raise ValueError('Changed target row')
        case=case_by_key[key];ref='reports_v3/asr_v24/cases.json#'+case['case_id']
        history=dict(version=24,artifact='reports_v3/asr_v24/cases.json',case_id=case['case_id'],mode='dates_only',
            state='PRIMARY_DATES_ONLY',original_status='DATE_PRIMARY_VERIFIED',reason=BLOCKERS[0])
        row.update(state='PRIMARY_DATES_ONLY',date_primary_verified='True',evidence_group='primary_dates_only',
            current_reasons_json=json.dumps(BLOCKERS,separators=(',',':')),
            current_refs_json=json.dumps([ref],separators=(',',':')),
            history_json=json.dumps(json.loads(row['history_json'])+[history],separators=(',',':')))
    dump(PUB/'cases.json',cases)
    with (PUB/'coverage.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(base[0]));writer.writeheader();writer.writerows(coverage)
    outcomes=[]
    collection=json.loads((PUB/'collection_revised.json').read_text())
    for original in collection:
        e=events[(original['symbol'],original['ex_date'])]
        outcomes.append(dict(symbol=e['symbol'],ex_date=e['ex_date'],record_date=e['record_date'],
            status='PRIMARY_DATES_ONLY',source_id=e['source_id'],document_ids=original['document_ids'],
            review_ref=REVIEW_FILE+'#events/'+str(e['index']),date_primary_verified=True,terms_primary_verified=False,
            all_documents_primary_reviewed=False,strict_pit_complete=False,blockers=BLOCKERS))
    dump(PUB/'events.json',outcomes)
    old=json.loads((ROOT/'reports_v3/asr_v23/summary.json').read_text())
    def stats(group,previous):
        value=deepcopy(previous);counts=Counter(r['state'] for r in group)
        value['state_counts']={k:counts[k] for k in previous['state_counts']}
        value['primary_date_associations']=sum(r['date_primary_verified']=='True' for r in group)
        return value
    summary=dict(name='asr',phase='v24-all-asr-primary-dates',status='PAPER_ONLY_BLOCKED',
        generated_at=datetime.now(timezone.utc).isoformat(),target_count=770,asr_targets=630,event_count=216,
        coverage=stats(coverage,old['coverage']),coverage_by_model={m:stats([r for r in coverage if r['model']==m],v)
            for m,v in old['coverage_by_model'].items()},untouched_coverage_rows=1268,
        publication_entry_counts=dict(Counter(c['publication_entry_relation'] for c in cases)),
        source_history_references=sum(len(json.loads(r['history_json'])) for r in coverage),
        new_primary_date_associations=770,new_settlement_passes=0,new_pnl_computed=False,qualified_win_rate=None,
        win_rate_improvement_proven=False,model_retrained=False,new_market_backtest=False,
        complete_event_coverage=False,strict_pit_complete=False,live_trading_approved=False,
        original_overdue_batches_closed=0,settlement_arithmetic_verification_performed=False,settlement_arithmetic_error_cny=None,
        network_requests=575,review_sha256=sha(ROOT/REVIEW_FILE),external_review='NOT_USED_USER_REQUEST',
        preregistration_commit='c131e8d',discovery_amendment_commit='267ae96',source_contract_commit='9afceb3',
        visual_review_commit=REVIEW_COMMIT,output_sha256={str(p.relative_to(ROOT)):sha(p) for p in
            [PUB/'cases.json',PUB/'events.json',PUB/'coverage.csv']})
    dump(PUB/'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2));return summary


if __name__=='__main__':build()
