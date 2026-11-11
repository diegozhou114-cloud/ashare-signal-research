"""Independent read-only recomputation; does not import the publisher or its validator."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess

from bs4 import BeautifulSoup
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v34'


def read(path):return json.loads((ROOT/path).read_bytes())
def digest(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def table(path):
    with (ROOT/path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))


def verify(freeze):
    contract_path='research/asr_v34_result_contract.json'
    assert (ROOT/contract_path).read_bytes()==subprocess.check_output(['git','show',freeze+':'+contract_path],cwd=ROOT)
    contract=read(contract_path)
    for path,expected in contract['files_sha256'].items():
        if path=='research/verify_primary_repair_v34.py':
            snapshot=(PUB/'initial_auditor.py').read_bytes() if (PUB/'initial_auditor.py').exists() else (ROOT/path).read_bytes()
            assert hashlib.sha256(snapshot).hexdigest()==expected
            assert snapshot==subprocess.check_output(['git','show',freeze+':'+path],cwd=ROOT)
        else:assert digest(path)==expected,path
    registration=read('research/asr_v34_primary_repair.json')
    assert (ROOT/'research/asr_v34_primary_repair.json').read_bytes()==subprocess.check_output(['git','show','dddd884:research/asr_v34_primary_repair.json'],cwd=ROOT)
    for path,expected in registration['input_sha256'].items():assert digest(path)==expected,path
    amendment=read('research/asr_v34_pagination_amendment.json')
    assert (ROOT/'research/asr_v34_pagination_amendment.json').read_bytes()==subprocess.check_output(['git','show','0f1b837:research/asr_v34_pagination_amendment.json'],cwd=ROOT)
    for path,expected in amendment['initial_files_sha256'].items():assert digest(path)==expected,path
    req=read('reports_v3/asr_v34/requests.json');docs=read('reports_v3/asr_v34/documents.json');dirs=read('reports_v3/asr_v34/directories.json')
    assert len(req)==49<=72 and req[:11]==read('reports_v3/asr_v34/initial/requests.json')
    for r in req:
        assert digest(r['file'])==r['sha256']
        assert (ROOT/r['file']).read_bytes().startswith(b'%PDF') is r['is_pdf']
    assert sum(r['is_pdf'] for r in req)==9<=12
    expected_docs={};raw_count=unique_count=0
    for directory in dirs:
        rows=[];seen={};duplicate=[]
        for receipt in directory['receipts']:
            assert digest(receipt['file'])==receipt['sha256']
            body=read(receipt['file']);assert body['totalAnnouncement']==directory['total_raw_rows']
            new=body['announcements'] or []
            assert not rows or set(str(x['announcementId']) for x in new)-set(seen)
            for row in new:
                key=str(row['announcementId'])
                if key in seen:
                    assert row==seen[key];duplicate.append(dict(announcement_id=key,raw_position=len(rows)))
                else:seen[key]=row
                rows.append(row)
        assert len(rows)==directory['total_raw_rows'] and duplicate==directory['exact_duplicate_rows']
        assert len(seen)==len(directory['announcements'])
        raw_count+=len(rows);unique_count+=len(seen)
        for meta in directory['announcements']:
            assert meta['raw']==seen[meta['announcement_id']]
            title=html.unescape(re.sub('<[^>]+>','',meta['raw']['announcementTitle']))
            assert title==meta['title']
            if any(s in title for s in registration['collection']['issuer_subjects']) and any(a in title for a in registration['collection']['issuer_actions']):
                expected_docs[meta['announcement_id']]=directory['index']
    assert (raw_count,unique_count)==(742,740)
    assert {d['announcement_id']:d['event_index'] for d in docs}==expected_docs
    assert len(docs)==18 and sum(d['source_available'] for d in docs)==17
    assert [d['announcement_id'] for d in docs if not d['source_available']]==['1200008448']
    review=read('reports_v3/asr_v34/source_review.json');prior=read('reports_v3/asr_v33/source_review.json')
    assert [e['index'] for e in review['events']]==registration['event_indices']
    extracted={};quote_count=0
    def text_for(path,h):
        assert digest(path)==h
        if path not in extracted:extracted[path]=[p.extract_text() or '' for p in PdfReader(ROOT/path).pages]
        return extracted[path]
    def walk(obj):
        nonlocal quote_count
        if isinstance(obj,dict):
            if {'announcement_id','source_file','source_sha256','page','start','end','quote'}<=obj.keys():
                text=text_for(obj['source_file'],obj['source_sha256'])[obj['page']-1]
                assert text[obj['start']:obj['end']]==obj['quote'];quote_count+=1
            else:
                for k,v in obj.items():
                    if k not in ['documents','reading_sheets']:walk(v)
        elif isinstance(obj,list):
            for v in obj:walk(v)
    walk(review['events'])
    for d in docs:
        if d['source_available']:
            assert text_for(d['source_file'],d['source_sha256'])==[p['text'] for p in d['pages']]
    law_text={}
    for law in review['laws']:
        source=law['source'];assert digest(source['file'])==source['sha256']
        body=BeautifulSoup((ROOT/source['file']).read_bytes(),'html.parser').select_one('.TRS_Editor').get_text(' ',strip=True)
        assert body==law['text'] and law['evidence']==[dict(start=0,end=len(body),quote=body)]
        law_text[law['name']]=''.join(body.split())
    assert set(law_text)=={'mof85','mof101','sh85','sh101'}
    for name in ['mof101','sh101']:
        text=law_text[name]
        assert '全额计入应纳税所得额' in text and '暂减按50%' in text and '统一适用20%' in text
        assert '持股期限超过1年的，股息红利所得暂免征收个人所得税' in text
        assert '股权登记日在2015年9月8日之后' in text
    bands=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
    rates=dict(zip(bands,['0.2','0.1','0']))
    for e in review['events']:
        old=next(o for o in prior['events'] if o['index']==e['index'])
        assert e['fields']==old['fields'] and e['documents']==old['documents']
        assert e.get('source_conflicts',[])==old.get('source_conflicts',[])
        if e['index'] in [114,188]:
            assert e['record_date']>'2015-09-08'
            assert all(e['fields'][k]['value']=='0' for k in ['bonus_per_share','transfer_per_share'])
            tax=e['tax_terms'];assert tax['final_rates']==rates and tax['final_rates_basis'].startswith('STATUTORY_')
            assert tax['initial_withholding_rate']=='0' and tax['investor_scope']==old['tax_terms']['investor_scope']
            assert '无限售流通股的个人' in ''.join(''.join(q['quote'].split()) for q in tax['evidence'])
            assert tax['supplement_announced_units']==old['tax_terms']['supplement_announced_units']
            assert tax['supplement_per_share_announced']==old['tax_terms']['supplement_per_share_announced']
            for band,rate in rates.items():
                exact=Decimal(e['fields']['gross_cash_per_share']['value'])*10*Decimal(rate)
                coefficients=tax['statutory_coefficients']
                assert Decimal(coefficients['exact_gross_times_rate'][band])==exact
                literal=tax['supplement_announced_units']['literal_amounts'][band]
                if literal is not None:assert Decimal(coefficients['announced_minus_statutory'][band])==Decimal(literal)-exact
            assert tax['account_tax_deduction_verified'] is False
        else:
            assert e['tax_terms']==old['tax_terms'] and e['issuer_terms_complete']==old['issuer_terms_complete']
    summary=read('reports_v3/asr_v34/summary.json');events=read('reports_v3/asr_v34/event_gaps.json')
    old_events=read('reports_v3/asr_v33/event_gaps.json')
    assert Counter(e['review_state'] for e in events)==dict(ISSUER_TERMS_COMPLETE=49,PARTIAL_SOURCE_FIELDS=167)
    assert [e['index'] for e in events if e['tax']['final_rates']!=old_events[e['index']]['tax']['final_rates']]==[114,188]
    assert all(e['source_verified_ratios']==old_events[e['index']]['source_verified_ratios'] for e in events)
    for e in events:
        expected=set(old_events[e['index']]['public_evidence_gap_codes'])
        if e['index'] in [114,188]:expected.remove('FINAL_TAX_RATES_UNKNOWN')
        assert set(e['public_evidence_gap_codes'])==expected
    base=table('reports_v3/asr_v24/coverage.csv');overlay=table('reports_v3/asr_v34/association_gaps.csv')
    assert len(base)==len(overlay)==2038
    for a,b in zip(base,overlay,strict=True):assert all(b[k]==v for k,v in a.items())
    assert sum(r['source_inventory_scope']=='IN_216_EVENT_SOURCE_SCOPE' for r in overlay)==770
    assert sum(e['associations'] for e in events)==770 and len(events)==216
    pack=read('reports_v3/asr_v34/new_visual_pack.json');sheets=read('reports_v3/asr_v34/new_reading_sheets.json')
    assert len(pack)==9 and sum(len(d['pages']) for d in pack)==29 and len(sheets)==11
    for d in pack:
        assert [p['page'] for p in d['pages']]==[p for s in sheets if s['announcement_id']==d['announcement_id'] for p in s['pages']]
        for p in d['pages']:assert digest(p['image_file'])==p['image_sha256']
    for s in sheets:assert digest(s['image_file'])==s['image_sha256']
    old_file_count=0
    for version in ['v8','v11']:
        frozen=read('reports_v3/asr_'+version+'/summary.json')
        for filename,expected in frozen['all_output_sha256'].items():
            path='data_research/asr_'+version+('/results/' if version=='v8' else '/')+filename
            assert digest(path)==expected,path;old_file_count+=1
    old=read('reports_v3/asr_v8/summary.json')
    for fold in old['model_folds']:assert digest(fold['file'])==fold['sha256']
    for path,expected in old['source_sha256'].items():assert digest(path)==expected
    v35=read('research/asr_common_replay_contract_v35.json')
    for path,expected in v35['frozen_input_sha256'].items():assert digest(path)==expected
    assert not v35['evidence_modes']['historical_simulation']['requires_real_broker_receipts']
    assert v35['evidence_modes']['broker_reconciliation']['requires_real_broker_receipts']
    assert v35['implementation_complete'] is False
    assert summary['qualified_win_rate'] is None and summary['new_pnl_computed'] is False
    tests=read('reports_v3/asr_v34/test_results.json');assert tests['successful'] and tests['tests_run']==92
    result=dict(status='PASS_INDEPENDENT_RECOMPUTATION',result_freeze_commit=freeze,
        frozen_result_files=len(contract['files_sha256']),frozen_registered_input_files=len(registration['input_sha256']),
        original_v8_v11_output_hashes_verified=old_file_count,original_weight_files_verified=len(old['model_folds']),
        original_source_files_verified=len(old['source_sha256']),pdfs_reextracted=len(extracted),pages_reextracted=sum(map(len,extracted.values())),
        quote_spans_checked=quote_count,law_bodies_reextracted=4,raw_directory_rows=raw_count,unique_directory_rows=unique_count,
        full_original_association_rows_preserved=2038,source_associations=770,new_final_statutory_band_sets=2,
        new_ratio_fields=0,actual_broker_reconciliation=False,historical_simulation_requires_broker_receipts=False,
        same_agent_separate_code_path=True,external_review='NOT_USED_USER_REQUEST',images_independently_rerendered=False,
        tests_run=92,source_script_sha256=digest('research/verify_primary_repair_v34.py'),
        initial_auditor_snapshot_verified=True,
        current_auditor_matches_initial_snapshot=digest('research/verify_primary_repair_v34.py')==contract['files_sha256']['research/verify_primary_repair_v34.py'],
        network_requests=0,new_market_backtest=False,new_pnl_computed=False,qualified_win_rate=None)
    with (PUB/'verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--freeze',required=True);verify(parser.parse_args().freeze)
