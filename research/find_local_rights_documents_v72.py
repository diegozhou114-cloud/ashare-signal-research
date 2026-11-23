"""Find title/date leads in existing acquisition metadata, never request a source."""
from collections import Counter
from datetime import date,timedelta
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def rows(path):
    with (ROOT/path).open()as handle:return list(csv.DictReader(handle))


def run(protocol):
    spec=json.loads((ROOT/protocol).read_text())
    for path,digest in spec['input_sha256'].items():assert sha(path)==digest,path
    targets=rows(spec['targets']);documents=rows(spec['document_table'])
    supplemental={r['original_index']:r for r in rows(spec['supplement_accounting'])}
    leads=[]
    for index,document in enumerate(documents):
        title=document['title']
        if not re.search(spec['title_pattern'],title):continue
        for target_index,target in enumerate(targets):
            if target['symbol']!=document['symbol']:continue
            ex=date.fromisoformat(target['ex_date']);published=date.fromisoformat(document['published_date'])
            if not ex-timedelta(days=spec['window_before_calendar_days'])<=published<=ex+timedelta(days=spec['window_after_calendar_days']):continue
            overlay=supplemental.get(document['index'])
            if overlay:assert overlay['symbol']==document['symbol']and overlay['announcement_id']==document['announcement_id']
            file=overlay['effective_source_file']if overlay else document['source_file']
            digest=overlay['effective_source_sha256']if overlay else document['source_sha256']
            present=bool(file)and (ROOT/file).is_file()
            hash_ok=bool(present and digest and sha(file)==digest)
            leads.append(dict(target_index=target_index,symbol=target['symbol'],target_record_date=target['record_date'],
                target_ex_date=target['ex_date'],document_row_index=index,announcement_id=document['announcement_id'],
                published_date=document['published_date'],title=title,
                source_status=overlay['effective_acquisition_status']if overlay else document['source_status'],
                source_file=file,source_sha256=digest,local_file_present=present,source_hash_matches=hash_ok,
                exact_event_terms_verified=False))
    out=ROOT/spec['output'];out.mkdir(parents=True,exist_ok=False)
    fields=['target_index','symbol','target_record_date','target_ex_date','document_row_index','announcement_id',
            'published_date','title','source_status','source_file','source_sha256','local_file_present','source_hash_matches','exact_event_terms_verified']
    with (out/'implementation_leads.csv').open('x',newline='')as handle:
        writer=csv.DictWriter(handle,fieldnames=fields,lineterminator='\n');writer.writeheader();writer.writerows(leads)
    summary=dict(status='METADATA_LEADS_ONLY_NO_NEW_EVENT_CERTIFICATION',target_events=len(targets),
        original_document_metadata_rows=len(documents),supplemental_accounting_rows=len(supplemental),lead_rows=len(leads),
        target_events_with_leads=len({r['target_index']for r in leads}),
        unique_cached_documents=len({r['source_sha256']for r in leads if r['source_hash_matches']}),
        lead_source_states=dict(Counter(r['source_status']for r in leads)),
        candidates_without_leads=[i for i in range(len(targets))if not any(r['target_index']==i for r in leads)],
        source_tables_are_not_complete_company_histories=True,new_financial_values_read=0,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,qualified_win_rate=None,
        output_sha256={'implementation_leads.csv':sha(out/'implementation_leads.csv')})
    with (out/'summary.json').open('x')as handle:json.dump(summary,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    print(json.dumps(leads,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
