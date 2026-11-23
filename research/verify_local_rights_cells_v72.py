"""Re-extract every registered page and verify sealed manual field derivations."""
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pymupdf

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def sealed(path):
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',path],cwd=ROOT,text=True).strip()
    assert commit and subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)==(ROOT/path).read_bytes(),path
    return commit


def compact(value):return re.sub(r'\s+','',value)


def literal_in_source(literal, quotations):
    # Keep whitespace between numeric table cells; compact text joins distinct numbers.
    return re.search(r'(?<![\d.])'+re.escape(literal)+r'(?![\d.])','\n'.join(quotations)) is not None


def run(contract):
    audit=json.loads((ROOT/contract).read_text());audit_commit=sealed(contract)
    tests=json.loads((ROOT/audit['test_receipt']).read_text());sealed(audit['test_receipt'])
    assert tests['status']=='PASS'and tests['exit_code']==0 and tests['tests_run']==2 and tests['spec_sha256']==sha(contract)
    assert tests['implementation_sha256']==audit['implementation_sha256']
    for path,digest in audit['input_sha256'].items():assert sha(path)==digest,path
    spec=json.loads((ROOT/audit['protocol']).read_text());registration=sealed(audit['protocol'])
    for path,digest in spec['input_sha256'].items():assert sha(path)==digest,path
    manifest=json.loads((ROOT/spec['page_manifest']).read_text());sealed(spec['page_manifest'])
    review=json.loads((ROOT/audit['review']).read_text());review_commit=sealed(audit['review'])
    assert review['protocol_sha256']==sha(audit['protocol'])and review['page_manifest_sha256']==sha(spec['page_manifest'])
    assert len(spec['documents'])==8 and len(manifest['pages'])==23
    pages={};documents={d['announcement_id']:d for d in spec['documents']}
    for source in spec['documents']:
        assert sha(source['file'])==source['sha256']
        document=pymupdf.open(ROOT/source['file'])
        selected=[p for p in manifest['pages']if p['announcement_id']==source['announcement_id']]
        assert [p['page']for p in selected]==list(range(1,len(document)+1))
        for entry in selected:
            text=document[entry['page']-1].get_text()
            assert text==(ROOT/entry['text_file']).read_text()
            assert sha(entry['text_file'])==entry['text_sha256']and sha(entry['image_file'])==entry['image_sha256']
            assert entry['source_file']==source['file']and entry['source_sha256']==source['sha256']
            pages[(source['announcement_id'],entry['page'])]=(entry,text)
    assert review['documents_text_and_visually_reviewed']==8 and review['full_pages_text_and_visually_reviewed']==23
    assert review['visual_pages']==[dict(announcement_id=p['announcement_id'],page=p['page'],image_file=p['image_file'],
        image_sha256=p['image_sha256'],visual_reviewed=True)for p in manifest['pages']]
    quotes={}
    for claim in review['claims']:
        assert claim['claim_id']not in quotes
        entry,text=pages[(claim['announcement_id'],claim['page'])]
        assert text[claim['start']:claim['end']]==claim['quote']and claim['quote']
        assert text.count(claim['quote'])==1
        assert all(claim[k]==entry[k]for k in ['source_file','source_sha256','text_file','text_sha256','image_file','image_sha256'])
        quotes[claim['claim_id']]=claim
    assert {q['announcement_id']for q in quotes.values()}==set(documents)
    checked=Counter()

    def verify_fields(value,pointer,document_id):
        if isinstance(value,list):
            for i,child in enumerate(value):verify_fields(child,pointer+'/'+str(i),document_id)
        elif isinstance(value,dict):
            if 'method'in value and 'value'in value:
                method=value['method'];checked[method]+=1
                proof=[quotes[p]for p in value['proofs']]
                assert all(q['announcement_id']==document_id for q in proof)
                text=''.join(compact(q['quote'])for q in proof)
                if method=='UNKNOWN_NOT_INFERRED':
                    assert value['value']is None and value['reason']
                elif method=='EXPLICIT_ANNOUNCED_DATE':
                    literal=compact(value['source_literal']);assert literal in text
                    match=re.fullmatch(r'(\d{4})年(\d{1,2})月(\d{1,2})日',literal);assert match
                    assert value['value']=='%04d-%02d-%02d'%tuple(map(int,match.groups()))
                elif method in ['LITERAL_PER_SHARE','PER10_DIVISION','TABLE_ZERO_VISUALLY_CONFIRMED']:
                    literal=value['source_literal'];assert literal is not None and literal_in_source(literal,[q['quote']for q in proof])
                    assert Decimal(literal)/Decimal(value['unit_shares'])==Decimal(value['value'])
                    if method=='PER10_DIVISION':assert value['unit_shares']=='10'and '每10股'in text
                    if method=='LITERAL_PER_SHARE':assert value['unit_shares']=='1'and '每股'in text
                    if method=='TABLE_ZERO_VISUALLY_CONFIRMED':
                        assert pointer.endswith('/bonus_per_share')and document_id=='1200889742'
                        assert '送红股'in text and '三、股份总数266,700,000100.00%0400,050,000666,750,000100.00%'in text
                elif method=='EXPLICIT_NEGATIVE':
                    assert value['value']=='0'
                    expected='不送红股'if pointer.endswith('/bonus_per_share')else '不进行资本公积金转增股本'if pointer.endswith('/transfer_per_share')else '不进行现金分红'
                    assert expected in text
                else:raise ValueError('Unrecognized field method '+method)
            for key,child in value.items():verify_fields(child,pointer+'/'+key,document_id)

    with (ROOT/spec['all_candidates']).open()as handle:original=list(csv.DictReader(handle))
    assert len(review['events'])==len(original)==17
    certified={int(t['target_index'])for t in spec['source_available_candidates']}
    assert certified=={2,3,5,6,9,10}
    coverage=[]
    for i,(old,event)in enumerate(zip(original,review['events'])):
        assert event['target_index']==i and all(str(event[k])==v for k,v in old.items())
        assert all(event[k]is False for k in ['actual_entitlement_verified','identity_continuity_verified','original_signal_pit_recertified',
            'actual_cash_credit_verified','actual_share_credit_verified','new_share_tax_age_verified','complete_event_rights_verified','account_replay_eligible'])
        if i in certified:
            fields=event['fields'];assert fields['record_date']['value']==old['record_date']and fields['ex_date']['value']==old['ex_date']
            assert documents[event['primary_document_id']]['symbol']==old['symbol']
            verify_fields(fields,'/fields',event['primary_document_id']);verify_fields(event['tax_observations'],'/tax_observations',event['primary_document_id'])
            assert event['issuer_cash_component_verified']is True
            assert event['full_component_vector_verified']==all(fields[k]['value']is not None for k in ['cash_per_share','bonus_per_share','transfer_per_share'])
            if i in [5,9]:assert event['tax_observations']['capital_transfer_tax_exempt']is None
            if i==10:
                assert fields['share_credit_date_announced']['value']is None and fields['first_trading_date_announced']['value']=='2016-06-13'
                assert event['tax_observations']['capital_transfer_tax_exempt']is True
                proof=''.join(compact(quotes[p]['quote'])for p in event['tax_observations']['capital_transfer_tax_proofs'])
                assert '股本溢价发行收入'in proof and '公司本次资本公积金转增股本不扣税'in proof
        else:
            assert event['fields']=={}and event['issuer_cash_component_verified']is False and event['full_component_vector_verified']is False
        row=dict(old,target_index=i,source_review_state=event['source_review_state'])
        row.update({k:event['fields'].get(k,{}).get('value')for k in ['cash_per_share','bonus_per_share','transfer_per_share',
            'cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']})
        row.update(full_component_vector_verified=event['full_component_vector_verified'],complete_event_rights_verified=False,account_replay_eligible=False)
        coverage.append(row)
    chain=review['correction_chain'];assert chain['old_document']=='1200831188'and chain['date_correction']=='1200870751'and chain['final_document']=='1200889742'
    text=[compact(quotes[p]['quote'])for p in chain['proofs']]
    assert '2015年4月20日'in text[0]and '2015年4月21日'in text[0]
    assert '更改后的实施日期详见随后另行公告更新版'in text[1]
    assert '2015年4月29日'in text[2]and '2015年4月30日'in text[2]
    anomaly=review['source_anomalies'][0];assert anomaly['symbol']=='sh601599'
    assert all(n in quotes[anomaly['proof']]['quote']for n in ['940,050,057','95,656,348'])
    assert all(review[k]==0 for k in ['new_http_requests','new_market_requests','new_fills','new_account_replays'])
    assert review['qualified_win_rate']is None and review['whole_history_net_metrics']is None
    changes=subprocess.check_output(['git','diff','--name-status',spec['preserve_base_commit']],cwd=ROOT,text=True).splitlines()
    assert all(line.startswith('A\t')for line in changes)
    assert sha('research/macos_sim_probe.swift')==spec['unrelated_swift_sha256']
    out=ROOT/audit['output'];out.mkdir(parents=True,exist_ok=False)
    with (out/'coverage.csv').open('x',newline='')as handle:
        writer=csv.DictWriter(handle,fieldnames=list(coverage[0]),lineterminator='\n');writer.writeheader();writer.writerows(coverage)
    summary=dict(status='PAPER_ONLY_BLOCKED',target_events=17,calendar_legs=15,source_reviewed_events=6,
        events_without_matching_local_review=11,issuer_documents=8,full_pages_text_and_visually_reviewed=23,
        exact_quotations_checked=len(quotes),cash_components_source_verified=6,positive_cash_components=5,
        full_cash_bonus_transfer_vectors=2,announced_share_credit_dates=2,announced_share_listing_dates=3,
        qualified_limit_references=0,complete_period_rights_certified=0,account_replay_eligible=0,
        old_date_arrangement_retained_and_superseded=True,source_table_anomalies_retained=True,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={'coverage.csv':sha(out/'coverage.csv')})
    with (out/'summary.json').open('x')as handle:json.dump(summary,handle,ensure_ascii=False,indent=2);handle.write('\n')
    result=dict(status='PASS_SOURCE_QUOTATIONS_AND_FIELD_DERIVATIONS_ONLY_NO_ACCOUNT_SETTLEMENT',
        registration_commit=registration,audit_contract_commit=audit_commit,review_commit=review_commit,
        verified_at=datetime.now(timezone.utc).isoformat(),source_documents_reextracted=8,source_pages_reextracted=23,
        rendered_page_fingerprints_checked=23,exact_quotations_checked=len(quotes),field_methods_checked=dict(checked),
        visual_reading_is_manual_declaration_not_proven_by_code=True,input_fingerprints_checked=len(spec['input_sha256']),
        all17_original_candidates_retained=True,all_prior_tracked_files_preserved=True,new_tests_passed=2,old_tests_rerun=0,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={p.name:sha(p)for p in sorted(out.iterdir())})
    with (out/'verification.json').open('x')as handle:json.dump(result,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
