"""Append-only audit repair: verify extracted text bytes before decoded quotations."""
from datetime import datetime,timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT/path).read_text())


def extracted_bytes_equal(path,text):
    return path.read_bytes()==text.encode('utf-8')


def run():
    repair_path='research/asr_v74_text_bytes_audit.json'
    repair=load(repair_path)
    for name,digest in repair['input_sha256'].items():
        assert sha(name)==digest,name
    repair_commit=subprocess.check_output(['git','log','-1','--format=%H','--',repair_path],cwd=ROOT).decode().strip()
    for name in [repair_path,*repair['implementation_sha256']]:
        assert subprocess.check_output(['git','show',repair_commit+':'+name],cwd=ROOT)==(ROOT/name).read_bytes()
    tests=load(repair['test_receipt'])
    assert tests['status']=='PASS' and tests['new_tests']==2 and tests['exit_code']==0
    assert sha(tests['log_file'])==tests['log_sha256']
    assert 'Ran 2 tests' in (ROOT/tests['log_file']).read_text()
    protocol='research/asr_v74_local_rights_context.json';contract_path='research/asr_v74_context_audit.json'
    spec=load(protocol);contract=load(contract_path)
    for name,digest in {**spec['input_sha256'],**contract['input_sha256']}.items():
        assert sha(name)==digest,name
    registration=subprocess.check_output(['git','log','-1','--format=%H','--',contract_path],cwd=ROOT).decode().strip()
    for name in [contract_path,*contract['implementation_sha256']]:
        assert subprocess.check_output(['git','show',registration+':'+name],cwd=ROOT)==(ROOT/name).read_bytes()
    manifest=load(spec['manifest']);review=load('reports_v3/asr_v74/source_context_review.json')
    assert manifest['protocol_sha256']==review['protocol_sha256']==sha(protocol)
    assert review['page_manifest_sha256']==sha(spec['manifest'])
    documents={};texts={};selected=[];extracted=0
    assert len(manifest['documents'])==len(spec['documents'])==5
    for document,registered in zip(manifest['documents'],spec['documents']):
        assert all(document[k]==v for k,v in registered.items())
        assert sha(document['file'])==document['sha256']
        reader=PdfReader(ROOT/document['file'])
        pages=[p.extract_text() or '' for p in reader.pages]
        assert len(pages)==document['pages']==len(document['pages_manifest'])
        hits=[i for i,text in enumerate(pages,1) if re.search(spec['page_pattern'],re.sub(r'\s+','',text))]
        wanted={1}
        for i in hits:
            for n in range(1,len(pages)+1):
                if abs(n-i)<=spec['context_pages_each_side']:wanted.add(n)
        for i,(text,page) in enumerate(zip(pages,document['pages_manifest']),1):
            assert page['page']==i and sha(page['text_file'])==page['text_sha256']
            assert extracted_bytes_equal(ROOT/page['text_file'],text)
            assert page['extracted_characters']==len(text) and page['pattern_hit']==(i in hits)
            assert page['selected_for_visual_review']==(i in wanted)
            texts[(document['announcement_id'],i)]=(ROOT/page['text_file']).read_text();extracted+=1
            if i in wanted:
                assert sha(page['image_file'])==page['image_sha256']
                selected.append(dict(announcement_id=document['announcement_id'],page=i,
                    image_file=page['image_file'],image_sha256=page['image_sha256'],
                    text_file=page['text_file'],text_sha256=page['text_sha256'],
                    visual_reviewed=True,full_selected_page_read=True))
        documents[document['announcement_id']]=document
    assert extracted==392 and len(selected)==39
    assert review['visual_pages']==selected
    assert review['selected_pages_text_and_visually_reviewed']==39
    claims={c['claim_id']:c for c in review['claims']};assert len(claims)==8
    for claim in claims.values():
        document=documents[claim['announcement_id']];page=document['pages_manifest'][claim['page']-1]
        assert page['selected_for_visual_review'] is True
        assert claim['source_file']==document['file'] and claim['source_sha256']==document['sha256']
        for k in ['text_file','text_sha256','image_file','image_sha256']:assert claim[k]==page[k]
        assert texts[(claim['announcement_id'],claim['page'])][claim['start']:claim['end']]==claim['quote']
    old=load('reports_v3/asr_v72/source_review.json')
    assert review['previous_source_review_sha256']==sha('reports_v3/asr_v72/source_review.json')
    assert len(review['events'])==len(old['events'])==17
    for i,(event,previous) in enumerate(zip(review['events'],old['events'])):
        assert {k:v for k,v in event.items() if not k.startswith('v74_')}==previous
        assert event['v74_exact_candidate_event_newly_verified'] is False
        assert event['v74_context_review_state']==('RETROSPECTIVE_CASH_CONTEXT_WITH_UNRESOLVED_EX_DATE' if i==13 else 'NO_NEW_CONTEXT_SOURCE_FOR_CANDIDATE')
        assert event['account_replay_eligible'] is False
    ctx=review['historical_context']
    assert ctx['symbol']=='sh600200' and ctx['original_candidate_target_index']==13
    assert ctx['candidate_catalog_ex_date']==old['events'][13]['ex_date']=='2016-06-06'
    assert ctx['retrospective_cash_per_share']==str(Decimal(ctx['cash_per_ten_shares'])/10)=='0.023'
    for proof in ctx['cash_proofs']:
        compact=re.sub(r'\s+','',claims[proof]['quote'])
        assert '每10股派发现金红利0.23元（含税）' in compact
        assert '已于2016年5月27日实施完毕' in compact
    assert '自2016年6月6日开市起复牌' in re.sub(r'\s+','',claims[ctx['resume_proof']]['quote'])
    assert ctx['formal_resume_date']=='2016-06-06' and ctx['issuer_report_implementation_completed_date']=='2016-05-27'
    for name in ['actual_record_date','actual_ex_date','bonus_per_share','transfer_per_share','cash_pay_date',
                 'share_credit_date','new_share_listing_date']:
        assert ctx[name] is None,name
    for name in ['exact_candidate_match_verified','merger_prices_are_daily_limit_reference',
                 'original_signal_pit_recertified','identity_continuity_verified','complete_period_rights_verified',
                 'actual_entitlement_verified','actual_cash_credit_verified','actual_share_credit_verified','account_replay_eligible']:
        assert ctx[name] is False,name
    assert ctx['merger_issue_price_before']=='22.07' and ctx['merger_issue_price_after']=='22.05'
    assert ctx['retrospective_announcement_date']=='2016-07-02'>ctx['quote_date']=='2016-06-06'>ctx['signal_date']=='2016-05-23'
    assert ctx['statement_can_explain_history_only'] is True
    limits=review['source_limitations']
    assert limits[0]['announcement_id']=='1202326782' and limits[0]['pages']==31
    assert limits[0]['full_document_visually_reviewed'] is False
    assert not any(c['announcement_id']=='1202326782' for c in claims.values())
    assert review['unselected_pages_semantically_reviewed'] is False
    assert review['new_exact_candidate_events_verified']==review['new_http_requests']==review['new_market_requests']==0
    assert review['new_fills']==review['new_account_replays']==0 and review['qualified_win_rate'] is review['whole_history_net_metrics'] is None
    assert review['status']=='PAPER_ONLY_BLOCKED'
    changes=subprocess.check_output(['git','diff','--name-status',contract['preserve_base_commit']],cwd=ROOT).decode().splitlines()
    assert all(line.startswith('A\t') for line in changes)
    assert sha('research/macos_sim_probe.swift')==contract['unrelated_swift_sha256']
    receipt=dict(status='PASS',audited_at=datetime.now(timezone.utc).isoformat(),
        source_pdfs_checked=5,all_extracted_pages_recomputed=extracted,selected_images_hash_checked=len(selected),
        quoted_spans_checked=len(claims),original_candidate_records_preserved=17,
        retrospective_cash_statement_verified=True,actual_ex_date_verified=False,
        date_roles_kept_separate=True,garbled_source_excluded_from_negative_inference=True,
        raw_extracted_bytes_verified=True,old_tests_rerun=0,new_tests=2,new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        review_sha256=sha('reports_v3/asr_v74/source_context_review.json'),
        verifier_sha256=sha('research/verify_rights_context_bytes_v74.py'))
    with (ROOT/'reports_v3/asr_v74/verification.json').open('x') as handle:
        json.dump(receipt,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__=='__main__':
    run()
