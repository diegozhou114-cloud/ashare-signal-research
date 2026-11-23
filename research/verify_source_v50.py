"""Verify original PDF bytes, exact citations, renders and deliberately limited facts."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from decimal import Decimal as D
from urllib.parse import urlparse
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v50'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    name='research/asr_v50_source_review_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','5ae409c:'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for path,digest in plan['input_sha256'].items():assert sha(ROOT/path)==digest,path
    review=json.loads((PUB/'source_review.json').read_text())
    records=json.loads((PUB/'documents.json').read_text())
    texts={}
    for d in records:
        if not d['source_available']:continue
        assert urlparse(d['url']).hostname=='static.cninfo.com.cn'
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw==[p['text'] for p in d['pages']]
        assert '2013-03-01'<=d['published_date']<='2013-08-31'
        texts[d['announcement_id']]=raw
    assert len(records)==13 and len(texts)==7 and sum(map(len,texts.values()))==109
    citations=[]
    def walk(value):
        if isinstance(value,dict):
            if 'quote' in value:
                raw=texts[value['announcement_id']][value['page']-1]
                assert raw[value['start']:value['end']]==value['quote'] and value['quote']
                assert sha(ROOT/value['source_file'])==value['source_sha256'];citations.append(value)
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    walk(review)
    contexts={(d['announcement_id'],r['page']) for d in review['unique_documents'] for r in d['full_context']}
    assert len(contexts)==109
    visual=json.loads((PUB/'visual_manifest.json').read_text())
    assert visual['source_render_manifest_sha256']==sha(PUB/'render_manifest.json')
    assert {(r['announcement_id'],r['page']) for r in visual['pages']}==contexts
    assert len(visual['contacts'])==28
    for r in visual['pages']+visual['contacts']:assert sha(ROOT/r['file'])==r['sha256'] and r['visually_reviewed']
    assert visual['visually_reviewed'] and not visual['external_review']
    rejected=review['rejected_document_responses']
    assert rejected==json.loads((PUB/'collection_verification.json').read_text())['rejected_document_responses'] and len(rejected)==6
    for r in rejected:
        raw=(ROOT/r['response_file']).read_bytes()
        assert sha(ROOT/r['response_file'])==r['response_sha256'] and not raw.startswith(b'%PDF')
        assert b'<script' in raw.lower()
    compact=lambda ident,page:re.sub(r'\s+','',texts[ident][page-1])
    first,second=compact('62566150',1),compact('62566150',2)
    for raw in [first,second]:
        for literal in ['股权登记日：2013年6月17日','除息日：2013年6月18日','现金红利发放日：2013年6月21日']:assert literal in raw,literal
    assert '证券代码：600059' in first and '证券简称：古越龙山' in first
    assert '股东大会于2012年4月19日' in compact('62431353',1)
    assert '二○一三年四月二十五日' in compact('62431353',2)
    assert '已经2013年4月25日' in first
    revision=''.join(compact('63014496',p) for p in [1,2])
    assert '年度报告' in revision and '半年度报告' in revision and '不影响公司2013年半年度报告其他内容' in revision
    e,=review['events'];f=e['fields']
    assert f['approval']['value'] is None and e['primary_dates_verified'] and not e['settlement_qualified']
    assert e['literal_conflicts']==dict(agm_meeting_date='2012-04-19',agm_signature_date='2013-04-25',implementation_approval_date='2013-04-25')
    assert f['record_date']['value']=='2013-06-17' and f['ex_date']['value']=='2013-06-18' and f['payment_date']['value']=='2013-06-21'
    assert D(f['cash_per_share']['value'])==D('.1') and D(f['initial_net_cash_per_share']['value'])==D('.095')
    for key,rate in [('short',D('.2')),('medium',D('.1')),('long',D('.05'))]:
        row=f[key+'_supplement_per_old_share']
        assert D(row['value'])==D('.1')*(rate-D('.05')) and row['reason'].startswith('Arithmetic only:')
    assert f['bonus_per_share']['value'] is f['transfer_per_share']['value'] is None
    assert not e['actual_broker_payment_proven'] and not e['later_context']['eligible_as_june_signal']
    assert not review['new_settlement_candidates'] and review['date_overlays']==[dict(symbol='sh600059',ex_date='2013-06-18',record_date='2013-06-17',source_id='62566150')]
    assert not review['all_selected_documents_available'] and not review['global_absence_of_correction_proven']
    result=dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY',file_records=13,unique_documents=7,unique_pages=109,
        exact_citations=len(citations),visually_reviewed_pages=109,visual_contact_sheets=28,external_review=False,
        rejected_html_responses=6,date_overlays=review['date_overlays'],settlement_candidates=[],unknown_share_zero_fields=2,
        agm_literal_date_conflict_preserved=True,supplement_amounts_arithmetic_only=True,actual_broker_payment_proven=False,
        new_replay_run=False,qualified_win_rate=None,input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'source_review.json',PUB/'visual_manifest.json']})
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':run()
