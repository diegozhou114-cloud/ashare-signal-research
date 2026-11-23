"""Re-extract every PDF and audit citations, gaps, visual manifests and nulls."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlparse
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v51'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    for commit,name in [('64b308f','asr_v51_source_review_plan.json'),
                        ('3b9f179','asr_v51_followup_plan.json'),
                        ('7a4e0d2','asr_v51_followup_review_plan.json')]:
        path='research/'+name
        assert (ROOT/path).read_bytes()==subprocess.check_output(['git','show',commit+':'+path],cwd=ROOT)
        plan=json.loads((ROOT/path).read_text())
        for file,digest in plan['input_sha256'].items():assert sha(ROOT/file)==digest,file
    review=json.loads((PUB/'source_review.json').read_text())
    records=[]
    for folder in [PUB,PUB/'followup']:
        records.extend(json.loads((folder/'documents.json').read_text()))
    texts,documents={},{}
    for d in records:
        if not d['source_available']:continue
        assert urlparse(d['url']).hostname=='static.cninfo.com.cn'
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw==[p['text'] for p in d['pages']]
        texts[d['announcement_id']]=raw;documents[d['announcement_id']]=d
    assert len(records)==17 and len(texts)==8 and sum(map(len,texts.values()))==60
    citations=[]
    def walk(value):
        if isinstance(value,dict):
            if 'quote' in value:
                ident=value['announcement_id'];raw=texts[ident][value['page']-1]
                assert value['quote'] and raw[value['start']:value['end']]==value['quote']
                assert value['source_file']==documents[ident]['source_file']
                assert value['source_sha256']==documents[ident]['source_sha256']
                citations.append(value)
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    walk(review)
    contexts={(d['announcement_id'],r['page']) for d in review['unique_documents'] for r in d['full_context']}
    assert contexts=={(ident,p) for ident,raw in texts.items() for p in range(1,len(raw)+1)}
    visual=json.loads((PUB/'visual_manifest.json').read_text())
    assert visual['visually_reviewed'] and not visual['external_review'] and visual['total_pages']==60
    visual_contexts=set();contacts=0
    for manifest in visual['manifests']:
        assert sha(ROOT/manifest['source_render_manifest'])==manifest['source_render_manifest_sha256']
        original=json.loads((ROOT/manifest['source_render_manifest']).read_text())
        assert not original['visually_reviewed']
        for row in manifest['pages']+manifest['contacts']:
            assert sha(ROOT/row['file'])==row['sha256'] and row['visually_reviewed']
        visual_contexts.update((r['announcement_id'],r['page']) for r in manifest['pages'])
        contacts+=len(manifest['contacts'])
        assert {(r['announcement_id'],r['page']) for c in manifest['contacts'] for r in c['pages']}=={(r['announcement_id'],r['page']) for r in manifest['pages']}
    assert visual_contexts==contexts and contacts==16
    rejected=review['rejected_document_responses']
    assert rejected==json.loads((PUB/'collection_verification.json').read_text())['rejected_document_responses']
    assert len(rejected)==5 and len(review['unavailable_documents'])==9
    for row in rejected:
        raw=(ROOT/row['response_file']).read_bytes()
        assert sha(ROOT/row['response_file'])==row['response_sha256'] and not raw.startswith(b'%PDF') and b'<script' in raw.lower()
    compact=lambda ident,p:re.sub(r'\s+','',texts[ident][p-1])
    for p in [1,2]:
        raw=compact('62566620',p)
        assert '股权登记日：2013年6月17日' in raw and '除息日：2013年6月18日' in raw
        assert '现金红利发放日：2013年6月21日' in raw
    recap=compact('62837657',1)
    assert '股权登记日为2012年6月17日' in recap and '除息日为2012年6月18日' in recap
    assert '现金红利发放日为2013年6月21日' in recap
    assert '现场会议时间：2013年5月15日' in compact('62495406',1)
    assert '4公司2012年度利润分配方案' in compact('62495406',2)
    assert '2012年00.5076,664,475' in compact('62422223',25)
    assert '2012年00.5076,664,475' in compact('63773639',23)
    assert '公司已于2013年6月实施了2012年度利润分配方案' in compact('63773639',23)
    correction=''.join(compact('63778958',p) for p in [1,2])
    assert all(t in correction for t in ['管理费用','长期股权投资','2011年','342,009,425.12','26.37','融资租赁','营业外支出'])
    assert '公司已于2013年4月2日' in correction
    e,=review['events'];f=e['fields']
    assert e['symbol']=='sh600277' and f['identity']['value']=='600277/亿利能源'
    assert f['approval_date']['value']=='2013-05-15' and f['payment_date']['value']=='2013-06-21'
    assert f['record_date']['value'] is f['ex_date']['value'] is None
    assert e['literal_dates']==dict(implementation=dict(record_date='2013-06-17',ex_date='2013-06-18',payment_date='2013-06-21'),
        later_issuance_recap=dict(record_date='2012-06-17',ex_date='2012-06-18',payment_date='2013-06-21'))
    assert Decimal(f['cash_per_share']['value'])==Decimal('.05')
    assert Decimal(f['initial_net_cash_per_share']['value'])==Decimal('.0475')
    assert Decimal(f['initial_withholding_rate']['value'])==Decimal('.05')
    for key in ['bonus_per_share','transfer_per_share','short_supplement_per_old_share','medium_supplement_per_old_share','long_supplement_per_old_share']:
        assert f[key]['value'] is None
    assert e['annual_plan_zeros']['bonus_per_share']==e['annual_plan_zeros']['transfer_per_share']=='0'
    assert not e['annual_plan_zeros']['execution_qualified'] and not e['primary_dates_verified'] and not e['settlement_qualified']
    assert not e['later_annual_context']['eligible_as_june2013_signal'] and not e['actual_broker_payment_proven']
    assert not any(c['target_record_or_ex_date_repaired'] for c in e['corrections'])
    assert not review['date_overlays'] and not review['new_settlement_candidates'] and not review['new_replay_run']
    assert not review['all_selected_documents_available'] and not review['global_absence_of_correction_proven']
    result=dict(status='PASS_SOURCE_PROVENANCE_CONFLICT_PRESERVED',file_records=17,unique_documents=8,
        unique_pages=60,exact_citations=len(citations),visually_reviewed_pages=60,visual_contact_sheets=16,
        rejected_html_responses=5,unavailable_budget_selections=4,cross_document_date_conflict_preserved=True,
        annual_zeros_remain_plan_scoped=True,date_overlays=[],settlement_candidates=[],new_replay_run=False,
        actual_broker_payment_proven=False,external_review=False,qualified_win_rate=None,
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'source_review.json',PUB/'visual_manifest.json']})
    with (PUB/'source_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':run()
