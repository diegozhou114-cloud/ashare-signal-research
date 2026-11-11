"""Validate v34 provenance and add statutory evidence to the full frozen population."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timezone
from decimal import Decimal as D
import html
import json
import re
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import hashlib

from pypdf import PdfReader

from collect_primary_repair_v34 import ROOT, PUB, REGISTRATION, AMENDMENT_COMMIT, checked_spec, sha
from prepare_source_repair_v33 import write_new
from asr_source_repair_v33 import prepare_overlay as prior_overlay, validate_quotes
from asr_evidence_gaps_v32 import RATIOS, TAX_BANDS, load_inputs, build
from record_primary_repair_v34 import statutory_rates, BASIS, OTHER_PERIOD, PROPOSALS, NOTES


REVIEW = 'reports_v3/asr_v34/source_review.json'


def check_collection(spec, directories, documents, requests):
    budget = spec['collection']
    assert len(requests) <= budget['maximum_requests'] == 72
    initial = json.loads((PUB/'initial/requests.json').read_text())
    assert requests[:len(initial)] == initial and len(initial) == 11
    assert sum(r.get('is_pdf',False) for r in requests) <= budget['maximum_pdf_documents'] == 12
    keys = Counter(json.dumps(r['key'],sort_keys=True) for r in requests)
    assert all(n <= budget['attempts_per_unique_request'] for n in keys.values())
    for r in requests:
        assert urlparse(r['key'][1]).hostname in budget['approved_source_hosts']
        assert urlparse(r['key'][1]).scheme == 'https'
        if r['state'] == 'RESPONSE':
            path=ROOT/r['file']; assert sha(path)==r['sha256'] and len(path.read_bytes())==r['bytes']
            assert path.read_bytes().startswith(b'%PDF') is r['is_pdf']
        else:
            assert r['state'] == 'ERROR'
    targets = {e['index']:e for e in spec['events'] if e['new_issuer_discovery']}
    assert [d['index'] for d in directories] == list(targets)
    selected = {}
    for directory in directories:
        target=targets[directory['index']]
        assert directory['complete'] and directory['symbol']==target['symbol']
        raw=[];seen=set();total=None
        assert len(directory['receipts'])<=budget['max_pages_per_issuer']
        for page,receipt in enumerate(directory['receipts'],1):
            assert receipt['page']==page and sha(ROOT/receipt['file'])==receipt['sha256']
            request=next(r for r in requests if r.get('file')==receipt['file'])
            method,url,payload=request['key']
            assert method=='POST' and payload['pageNum']==str(page) and payload['pageSize']=='30'
            assert payload['stock'].split(',')[0]==target['symbol'][2:]
            assert payload['seDate']==target['query_start']+'~'+target['query_end']
            token=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
            assert url==budget['announcement_endpoint']+'?asr_v34_page='+token
            body=json.loads((ROOT/receipt['file']).read_bytes());rows=body.get('announcements') or []
            assert body['totalAnnouncement']==receipt['total'] and (total is None or total==receipt['total'])
            total=receipt['total']
            assert len(rows)==min(30,max(0,total-(page-1)*30))
            ids={str(r['announcementId']) for r in rows}
            assert not rows or ids-seen, 'Repeated directory page'
            seen.update(ids);raw+=rows
        assert len(raw)==total==directory['total_raw_rows']
        catalog={r['announcement_id']:r for r in directory['announcements']}
        assert len(catalog)==len(directory['announcements'])==len(seen)
        unique={};duplicates=[]
        for position,row in enumerate(raw):
            ident=str(row['announcementId'])
            if ident in unique:
                assert unique[ident]==row
                duplicates.append(dict(announcement_id=ident,raw_position=position));continue
            unique[ident]=row;meta=catalog[ident]
            assert meta['raw']==row and meta['symbol']==target['symbol'] and row['secCode']==target['symbol'][2:]
            day=datetime.fromtimestamp(row['announcementTime']/1000,timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
            assert meta['published_date']==day
            assert target['query_start']<=meta['published_date']<=target['query_end']
            assert meta['title']==html.unescape(re.sub('<[^>]+>','',row['announcementTitle']))
            assert meta['url']=='https://static.cninfo.com.cn/'+row['adjunctUrl'].lstrip('/')
            if any(s in meta['title'] for s in budget['issuer_subjects']) and any(a in meta['title'] for a in budget['issuer_actions']):
                selected[ident]=dict(meta,event_index=target['index'])
        assert duplicates==directory['exact_duplicate_rows']
    assert [d['announcement_id'] for d in documents]==[k for k,v in sorted(selected.items(),key=lambda kv:(kv[1]['published_date'],kv[0]))]
    old={d['announcement_id']:d for d in json.loads((ROOT/'reports_v3/asr_v24/documents_revised.json').read_text()) if d.get('download_ok')}
    for d in documents:
        ident=d['announcement_id']
        assert all(d[k]==v for k,v in selected[ident].items())
        if d['source_available']:
            path=ROOT/d['source_file']; assert sha(path)==d['source_sha256']
            assert [p.extract_text() or '' for p in PdfReader(path).pages]==[p['text'] for p in d['pages']]
            if d['reused_frozen_pdf']:
                assert (d['source_file'],d['source_sha256'],d['url'])==(old[ident]['file'],old[ident]['sha256'],old[ident]['url'])
            else:
                request=next(r for r in requests if r.get('file')==d['source_file'])
                assert request['key']==['GET',d['url'],None] and request['is_pdf']
        else:
            assert ident=='1200008448' and not d.get('pages')
            attempt=next(r for r in requests if r['key']==['GET',d['url'],None])
            assert attempt['status_code']==200 and attempt['is_pdf'] is False
    return dict(requests=len(requests),raw_directory_rows=sum(d['total_raw_rows'] for d in directories),
                unique_directory_rows=sum(len(d['announcements']) for d in directories),
                newly_downloaded_pdfs=sum(d['source_available'] and not d['reused_frozen_pdf'] for d in documents))


def verify_event(e, prior, laws, documents):
    # Permit exactly the registered tax additions; preserve prior financial evidence byte-for-field.
    expected=deepcopy(prior)
    expected.update(prior_source_review='reports_v3/asr_v33/source_review.json',
        prior_source_review_sha256=sha(ROOT/'reports_v3/asr_v33/source_review.json'),
        v34_review_notes=NOTES[e['index']],new_discovery_review=e['new_discovery_review'])
    if e['index'] in [114,188]:
        t=expected['tax_terms'];t['final_rates']=statutory_rates(prior,laws);t['final_rates_basis']=BASIS
        t['statutory_law_refs']=['mof85','mof101','sh85','sh101']
        t['actual_tax_rounding_rule']='UNKNOWN_NOT_INFERRED_FROM_ISSUER_COEFFICIENT_PRECISION'
        units=t['supplement_announced_units']['unit_shares']
        exact={b:str(D(prior['fields']['gross_cash_per_share']['value'])*units*D(t['final_rates'][b])) for b in TAX_BANDS}
        t['statutory_coefficients']=dict(unit_shares=units,exact_gross_times_rate=exact,
            announced_minus_statutory={b:str(D(t['supplement_announced_units']['literal_amounts'][b])-D(exact[b]))
                if t['supplement_announced_units']['literal_amounts'][b] is not None else None for b in TAX_BANDS},
            calculation_role='THEORETICAL_COEFFICIENT_NOT_ACTUAL_ACCOUNT_DEBIT')
        expected['issuer_terms_complete']=expected['primary_terms_reviewed']=True
    assert e==expected, 'Unregistered field or certification change'
    own=[d for d in documents.values() if d.get('event_index')==e['index']]
    assert [d['announcement_id'] for d in e['new_discovery_review']]==[d['announcement_id'] for d in own]
    count=validate_quotes(e,documents)
    for record in e['new_discovery_review']:
        ident=record['announcement_id'];d=documents[ident]
        role=('UNREADABLE_ASSOCIATED_SOURCE' if not d['source_available'] else
              'OTHER_PERIOD_NOT_TARGET_ENTITLEMENT' if ident in OTHER_PERIOD else
              'PROPOSAL_OR_OPINION_NOT_IMPLEMENTATION_CERTIFICATION' if ident in PROPOSALS else
              'CURRENT_IMPLEMENTATION_REUSED' if ident==e['source_id'] else 'ASSOCIATED_SUPPLEMENT_REUSED')
        assert record['role']==role and record['source_available']==d['source_available']
        assert record['visual_text_reviewed'] is d['source_available']
        assert record['reused_prior_review'] is d.get('reused_frozen_pdf',False)
        assert [q['page'] for q in record['evidence']]==[p['page'] for p in d.get('pages',[])]
        assert all(q['quote']==p['text'].strip() for q,p in zip(record['evidence'],d.get('pages',[]),strict=True))
    return count


def prepare_overlay(review=None):
    registration=checked_spec(); spec,inputs=load_inputs()
    progress,_,_=prior_overlay()
    review=json.loads((PUB/'source_review.json').read_text()) if review is None else review
    assert review['registration_commit']==REGISTRATION and review['pagination_amendment_commit']==AMENDMENT_COMMIT
    assert review['new_visual_pack_sha256']==sha(PUB/'new_visual_pack.json')
    assert review['new_reading_sheets_sha256']==sha(PUB/'new_reading_sheets.json')
    assert review['all_available_source_documents_reviewed'] is True and review['all_associated_sources_available'] is False
    assert review['proposals_certify_actual_zero'] is False
    dirs=json.loads((PUB/'directories.json').read_text());docs=json.loads((PUB/'documents.json').read_text())
    requests=json.loads((PUB/'requests.json').read_text());collection=check_collection(registration,dirs,docs,requests)
    pack=json.loads((PUB/'new_visual_pack.json').read_text());sheets=json.loads((PUB/'new_reading_sheets.json').read_text())
    assert [d['announcement_id'] for d in pack]==[d['announcement_id'] for d in docs if d['source_available'] and not d['reused_frozen_pdf']]
    for d in pack:
        original=next(o for o in docs if o['announcement_id']==d['announcement_id'])
        assert d['source_sha256']==original['source_sha256']
        for p in d['pages']: assert sha(ROOT/p['image_file'])==p['image_sha256']
        assert [p['page'] for p in d['pages']]==[p for s in sheets if s['announcement_id']==d['announcement_id'] for p in s['pages']]
    for s in sheets: assert sha(ROOT/s['image_file'])==s['image_sha256']
    prior=json.loads((ROOT/'reports_v3/asr_v33/source_review.json').read_text())
    documents={d['announcement_id']:d for d in docs}
    for e in prior['events']:
        for d in e['documents']: documents.setdefault(d['announcement_id'],d)
    # Re-extract reused investor clauses, including114/188, without network.
    for e in prior['events']:
        if e['index'] in [114,188]:
            for d in e['documents']:
                assert sha(ROOT/d['source_file'])==d['source_sha256']
                assert [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]==[p['text'] for p in d['pages']]
    assert [e['index'] for e in review['events']]==registration['event_indices']
    quote_count=0
    for e in review['events']:
        old=next(p for p in prior['events'] if p['index']==e['index'])
        quote_count+=verify_event(e,old,review['laws'],documents)
        row=progress[e['index']];row['source_review']=REVIEW
        row['review_state']='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS'
    spec=deepcopy(spec);spec['phase']=registration['phase']
    spec['expected'].update(issuer_complete_events=49,partial_events=167)
    spec['paths']['progress']='reports_v3/asr_v34/term_review_progress.json'
    inputs=dict(inputs,**{spec['paths']['progress']:progress,REVIEW:review,'reports_v3/asr_v33/source_review.json':prior})
    events,linked,queue,summary=build(spec,inputs)
    before=json.loads((ROOT/'reports_v3/asr_v33/event_gaps.json').read_text())
    deltas=[]
    for old,new in zip(before,events,strict=True):
        if old!=new:
            assert new['index'] in registration['event_indices']
            deltas.append(dict(index=new['index'],removed_gap_codes=sorted(set(old['public_evidence_gap_codes'])-set(new['public_evidence_gap_codes'])),
                added_gap_codes=sorted(set(new['public_evidence_gap_codes'])-set(old['public_evidence_gap_codes']))))
    for q in queue:
        q.update(account_evidence_still_required_scope='REAL_BROKER_RECONCILIATION_ONLY',
                 historical_simulation_requires_broker_receipts=False,simulation_contract='research/asr_common_replay_contract_v35.json')
    summary.pop('inputs_sha256')
    summary.update(registration_commit=REGISTRATION,pagination_amendment_commit=AMENDMENT_COMMIT,input_sha256=registration['input_sha256'],
        repair_events=7,repair_associations=sum(e['associations'] for e in events if e['index'] in registration['event_indices']),
        network_requests=len(requests),registered_http_budget=72,new_issuer_complete_events=2,new_final_tax_band_sets=2,
        new_ratio_fields_verified=0,new_announced_date_values=0,new_source_fields_verified=0,
        new_readable_pdfs_reviewed=9,new_readable_pages_reviewed=29,new_reading_sheets_reviewed=11,
        source_quote_spans_checked=quote_count,law_bodies_reviewed=4,source_overlay_only=True,
        historical_simulation_requires_broker_receipts=False,collection_validation=collection)
    return progress,(events,linked,queue,summary),deltas


def publish():
    progress,(events,linked,queue,summary),deltas=prepare_overlay()
    for name,obj in [('term_review_progress.json',progress),('event_gaps.json',events),('repair_queue.json',queue),
                     ('summary.json',summary),('gap_changes.json',deltas)]:write_new(PUB/name,obj)
    with (PUB/'association_gaps.csv').open('x',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(linked[0]),lineterminator='\n');writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,list) else v for k,v in r.items()} for r in linked)
    print({k:summary[k] for k in ['review_states','repair_associations','public_evidence_gap_event_counts','collection_validation']})


if __name__=='__main__':
    publish()
