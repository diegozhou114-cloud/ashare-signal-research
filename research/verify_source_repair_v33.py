"""Verify committed repairs through raw PDFs and exports, without publisher imports."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v33'
BASE = '3cab6f1'
SPEC = 'research/asr_v33_source_gap_repair.json'
CONTRACT = 'research/asr_v33_repair_contract.json'
RATIOS = ('gross_cash_per_share','bonus_per_share','transfer_per_share')
CLOCKS = ('cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced')
BANDS = ('one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year')


def load(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def blob(commit, path):
    return subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)


def verify(commit):
    assert (ROOT/SPEC).read_bytes() == blob('2ef1bf9',SPEC)
    assert (ROOT/CONTRACT).read_bytes() == blob(commit,CONTRACT)
    spec, contract = load(SPEC), load(CONTRACT)
    for path,h in spec['input_sha256'].items():
        assert sha(path) == h, path
    for path,h in contract['files_sha256'].items():
        if path == 'research/verify_source_repair_v33.py':
            # Preserve the initial auditor snapshot. A CSV decoding repair may
            # change this auditor; its current digest is recorded in the receipt.
            assert hashlib.sha256(blob(commit,path)).hexdigest() == h
            continue
        assert sha(path) == h and (ROOT/path).read_bytes() == blob(commit,path), path
    pack, review = load('reports_v3/asr_v33/visual_pack.json'), load('reports_v3/asr_v33/source_review.json')
    sheets = load('reports_v3/asr_v33/reading_sheets.json')
    assert [e['index'] for e in pack] == [e['index'] for e in review['events']] == spec['event_indices']
    actual_text, available, unavailable, page_count = {}, [], [], 0
    for original,e in zip(pack,review['events'],strict=True):
        assert original['documents'] == e['documents']
        for d in original['documents']:
            ident = d['announcement_id']
            if not d['source_available']:
                unavailable.append(ident); assert not d['pages']; continue
            available.append(ident)
            assert sha(d['source_file']) == d['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            assert texts == [p['text'] for p in d['pages']]
            for p in d['pages']:
                assert sha(p['image_file']) == p['image_sha256']
            actual_text[ident] = (d,texts); page_count += len(texts)
            covered = [p for s in sheets if s['announcement_id']==ident for p in s['pages']]
            assert covered == list(range(1,len(texts)+1))
        assert e['all_associated_documents_reviewed'] is all(d['source_available'] for d in e['documents'])
    assert len(available)==14 and unavailable==['1200008448'] and page_count==47 and len(sheets)==16
    for s in sheets:
        assert sha(s['image_file']) == s['image_sha256']
    quotes = []
    def inspect(obj):
        if isinstance(obj,dict):
            if {'announcement_id','page','start','end','quote'} <= obj.keys():
                d,texts = actual_text[obj['announcement_id']]
                assert (obj['source_file'],obj['source_sha256'])==(d['source_file'],d['source_sha256'])
                text=texts[obj['page']-1]
                assert 0<=obj['start']<obj['end']<=len(text) and text[obj['start']:obj['end']]==obj['quote']
                quotes.append(obj)
            else:
                for k,v in obj.items():
                    if k not in ['documents','reading_sheets']:inspect(v)
        elif isinstance(obj,list):
            for v in obj:inspect(v)
    inspect(review)
    before_progress = load('reports_v3/asr_v30/batch09/term_review_progress.json')
    progress = load('reports_v3/asr_v33/term_review_progress.json')
    by_index = {e['index']:e for e in review['events']}
    assert len(progress)==216
    for old,new in zip(before_progress,progress,strict=True):
        assert old['index']==new['index']
        if new['index'] not in by_index:
            assert old==new;continue
        e=by_index[new['index']]
        expected=dict(old,source_review='reports_v3/asr_v33/source_review.json',
            review_state='ISSUER_TERMS_COMPLETE' if e['index'] in [69,113] else 'PARTIAL_SOURCE_FIELDS')
        assert new==expected
        assert {k:e['fields'][k]['value'] for k in RATIOS}==old['source_verified_ratios']
        if e['index'] in [21,124,134,202]:assert e['fields'][RATIOS[0]]['value'] is None
        if e['index'] in [114,134,188,207,212]:assert e['tax_terms']['final_rates'] is None
        if e['index'] in [69,113]:
            assert e['issuer_terms_complete'] and all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
        if e['index']==113:
            t=e['tax_terms'];gross=Decimal(e['fields'][RATIOS[0]]['value'])
            for b in BANDS:assert Decimal(t['final_rates'][b])*gross==Decimal(t['supplement_per_share_announced'][b])
        if e['index'] in [114,188]:
            t=e['tax_terms'];s=''.join(re.sub(r'\s+','',q['quote']) for q in t['evidence'])
            amounts=re.findall(r'每10股补缴税款(\d+\.\d+)元',s)
            assert len(amounts)==2 and t['supplement_announced_units']['unit_shares']==10
            assert list(t['supplement_announced_units']['literal_amounts'].values())==[*amounts,None]
            for b,amount in zip(BANDS,amounts):assert Decimal(t['supplement_per_share_announced'][b])*10==Decimal(amount)
        if e['index']==134:
            assert e['unresolved_gross_amount_conflict'] and not e['source_conflicts'][0]['resolved']
            assert len(e['documents'])==3
        if e['index']==212:assert e['fields'][CLOCKS[2]]['status']=='UNKNOWN'
        for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
            assert e[k] is False
    with (ROOT/'reports_v3/asr_v24/coverage.csv').open(encoding='utf-8-sig',newline='') as f:old_rows=list(csv.DictReader(f))
    with (PUB/'association_gaps.csv').open(encoding='utf-8-sig',newline='') as f:new_rows=list(csv.DictReader(f))
    assert len(old_rows)==len(new_rows)==2038
    cases=load('reports_v3/asr_v25/cases.json')
    key=lambda row:tuple(row[k] for k in ['account','batch_id','symbol','ex_date'])
    case_map={key(c):c for c in cases}
    assert len(case_map)==770
    mapped=Counter();target_models=Counter()
    for n,(old,new) in enumerate(zip(old_rows,new_rows,strict=True)):
        assert {k:new[k] for k in old}==old and int(new['coverage_row'])==n
        case=case_map.get(key(old))
        if case:
            assert int(new['source_event_index'])==case['event_index']
            assert new['source_inventory_scope']=='IN_216_EVENT_SOURCE_SCOPE'
            mapped[new['model']]+=1
            if case['event_index'] in by_index:target_models[new['model']]+=1
        else:assert new['source_inventory_scope']=='OUTSIDE_216_EVENT_SOURCE_SCOPE' and not new['source_event_index']
    assert dict(mapped)==dict(asr=630,ridge=128,tsp_reversal_adapted=12)
    assert sum(target_models.values())==41
    events=load('reports_v3/asr_v33/event_gaps.json');old_events=load('reports_v3/asr_v32/event_gaps.json')
    assert [e['index'] for e in events]==list(range(216))
    for old,new in zip(old_events,events,strict=True):
        if new['index'] not in by_index:assert old==new
    assert sum(v is not None for e in events for v in e['source_verified_ratios'].values())==367
    assert Counter(e['review_state'] for e in events)==dict(ISSUER_TERMS_COMPLETE=47,PARTIAL_SOURCE_FIELDS=169)
    date_values=sum(old['dates'][k]['value'] is None and new['dates'][k]['value'] is not None for old,new in zip(old_events,events) for k in CLOCKS)
    not_applicable=sum(old['dates'][k]['status']!=new['dates'][k]['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for old,new in zip(old_events,events) for k in CLOCKS)
    assert date_values==not_applicable==10
    summary=load('reports_v3/asr_v33/summary.json')
    assert summary['source_quote_spans_checked']==len(quotes)==100
    assert summary['review_states']==dict(Counter(e['review_state'] for e in events))
    assert summary['all_document_review_attestations']==dict(true=147,false=1,not_recorded=68)
    assert summary['qualified_win_rate'] is None and not summary['new_pnl_computed']
    tests=load('reports_v3/asr_v33/test_results.json')
    assert tests['current_tests_run']==sum(c['tests_run'] for c in tests['checks'])==59
    assert all(c['exit_code']==0 for c in tests['checks'])
    assert not tests['prior_880_regression_repeated']
    return dict(status='PASS_SOURCE_EVIDENCE_AND_FULL_POPULATION_OVERLAY',checked_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='2ef1bf9',result_freeze_commit=commit,source_script_sha256=sha('research/verify_source_repair_v33.py'),
        frozen_input_files_verified=len(spec['input_sha256']),frozen_result_files_verified=len(contract['files_sha256'])-1,
        initial_auditor_snapshot_verified=True,current_auditor_matches_initial_snapshot=sha('research/verify_source_repair_v33.py')==contract['files_sha256']['research/verify_source_repair_v33.py'],
        readable_pdfs_reextracted=14,pages_reextracted=47,quote_spans_checked=len(quotes),
        source_and_image_hashes_verified=True,reading_sheet_page_coverage_verified=True,images_independently_rerendered=False,
        full_association_original_columns_verified=2038,source_associations_verified=770,repair_associations_by_model=dict(target_models),
        unchanged_ratio_fields_verified=367,new_date_values_verified=date_values,new_not_applicable_dates_verified=not_applicable,
        same_agent_separate_pdf_and_export_code_path=True,external_review=False,
        new_settlement_passes=0,new_market_backtest=False,new_pnl_computed=False,qualified_win_rate=None,network_requests=0)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--result-commit',required=True);args=p.parse_args()
    result=verify(args.result_commit)
    with (PUB/'verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))
