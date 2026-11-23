"""Verify the negative source finding without running or changing any model."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess

import pymupdf
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def read(path):return json.loads((ROOT/path).read_text())
def compact(text):return ''.join(text.split())


def verify():
    self_name='research/verify_unresolved_entry_sources_v98.py'
    assert subprocess.check_output(['git','show','HEAD:'+self_name],cwd=ROOT)==(ROOT/self_name).read_bytes()
    protocols=['research/asr_v98_entry_sources.json','research/asr_v98_entry_discovery.json',
        'research/asr_v98_entry_canonical_discovery.json','research/asr_v98_exact_date_discovery.json']
    for name in protocols:
        for p,h in read(name)['frozen_sha256'].items():assert sha(p)==h,p
    previous='data_research/asr_v64/continuation_v97_relative_pause_20261118.json';prior=read(previous)
    for k in ['artifact_sha256','source_binding_input_sha256','protected_code_sha256']:
        for p,h in prior[k].items():assert sha(p)==h,p
    documents=[]
    renders=read('data_research/asr_v98/entry_sources_20261118/render_manifest.json')
    assert len(renders)==2
    for row in renders:
        assert sha(row['pdf'])==row['pdf_sha256'] and sha(row['image'])==row['image_sha256']
        doc=PdfReader(ROOT/row['pdf']);assert len(doc.pages)==1
        text=compact(doc.pages[0].extract_text());assert re.search('证券代码[：:]*600418',text[:200])
        assert '停牌' not in text and '复牌' not in text
        mu=pymupdf.open(ROOT/row['pdf']);page=mu[0];assert compact(page.get_text())==text
        fresh=page.get_pixmap(matrix=pymupdf.Matrix(1.4,1.4));old=pymupdf.Pixmap(ROOT/row['image'])
        assert (fresh.width,fresh.height,fresh.n,fresh.samples)==(old.width,old.height,old.n,old.samples)
        documents.append(dict(announcement_id=row['announcement_id'],file=row['pdf'],page_count=1,
                              exact_target_open_state_proven=False,absence_scope='Only these reviewed documents, not all possible sources'))
    collection=read('reports_v3/asr_v98/entry_sources_20261118/collection.json')
    assert collection['attempted_http_requests']==2 and len(collection['results'])==2
    for r in collection['results']:
        assert r['ok'] and r['attempts']==1 and r['response']['http_status']==200
        assert sha(r['response']['file'])==r['response']['sha256']
    receipts=['reports_v3/asr_v98/entry_discovery_20261118/discovery.json',
        'reports_v3/asr_v98/entry_canonical_discovery_20261118/discovery.json',
        'reports_v3/asr_v98/exact_date_discovery_20261118/discovery.json']
    statuses=[]
    for path in receipts:
        receipt=read(path);records=receipt.get('results',[receipt])
        for record in records:
            response=record['response'];assert sha(response['file'])==response['sha256']
            body=gzip.decompress((ROOT/response['file']).read_bytes())
            assert len(body)==response['bytes'];statuses.append(response['http_status'])
    assert statuses==[302,302,200,200,200]
    old_results='reports_v3/asr_v97/relative_no_sale_20261118/case_results.json'
    targets=[r for r in read(old_results) if r['signal_date']=='2013-03-15' and r['model']=='ridge']
    assert len(targets)==3 and sorted(r['slippage_bps'] for r in targets)==[5,10,20]
    for row in targets:
        assert row['net_return'] is row['net_pnl_cny'] is row['sleeve_positive'] is None
        assert {tuple(u[k] for k in ['symbol','date','reason']) for u in row['unknown_execution_inputs']}=={
            ('sh600418','2013-03-18','ENTRY_BAR_MISSING'),('sh600418','2013-03-18','MISSING_CURRENT_BAR')}
    output=ROOT/'reports_v3/asr_v98/entry_sources_20261118/source_verification.json'
    receipt=dict(status='REVIEWED_DOCUMENTS_DO_NOT_PROVE_TARGET_OPEN_STATE_NULL_RETAINED',verified_at=datetime.now(timezone.utc).isoformat(),
        auditor_sha256=sha(self_name),documents=documents,pages_pixel_identical=2,source_documents_http_requests=2,
        discovery_http_requests=5,discovery_statuses=statuses,total_new_http_requests=7,search_results_used_as_status_proof=False,
        source_absence_is_not_proof_of_trading_or_suspension=True,target_null_scenarios_retained=3,
        unchanged_parent_results_sha256=sha(old_results),new_classifications=0,new_quotes=0,new_fills=0,new_account_replays=0,
        new_model_fits=0,new_unseen_return_samples=0,qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        frozen_parent_artifacts_checked=len(prior['artifact_sha256']),frozen_parent_inputs_checked=len(prior['source_binding_input_sha256']),
        protected_sources_checked=len(prior['protected_code_sha256']),next_chronological_gap='sh600707 2013-04-01 MISSING_PREVIOUS_SESSION; sh600418 remains unresolved')
    with output.open('x') as out:json.dump(receipt,out,ensure_ascii=False,indent=2);out.write('\n')
    print(json.dumps(receipt,ensure_ascii=False))


if __name__=='__main__':verify()
