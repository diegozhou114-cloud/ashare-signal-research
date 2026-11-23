"""Re-extract original bytes and verify citations and deliberately scoped qualification."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlparse
from decimal import Decimal as D
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v49'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    name='research/asr_v49_source_review_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','a5b2f25:'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for path,digest in plan['input_sha256'].items():
        assert sha(ROOT/path)==digest,path
    review=json.loads((PUB/'source_review.json').read_text())
    records=[d for n in ['documents.json','supplement_documents.json'] for d in json.loads((PUB/n).read_text())]
    texts,unique={},{}
    for d in records:
        assert urlparse(d['url']).hostname in ['static.cninfo.com.cn','disc.static.szse.cn']
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw==[p['text'] for p in d['pages']]
        assert '2013-03-01'<=d['published_date']<='2013-08-31'
        assert d['symbol'][2:] in re.sub(r'\s+','',raw[0])
        texts[d['announcement_id']]=raw;unique[d['source_sha256']]=raw
    assert len(records)==11 and len(unique)==6 and sum(map(len,unique.values()))==33
    citations=[]
    def walk(value):
        if isinstance(value,dict):
            if 'quote' in value:
                raw=texts[value['announcement_id']][value['page']-1]
                assert raw[value['start']:value['end']]==value['quote'] and value['quote']
                assert sha(ROOT/value['source_file'])==value['source_sha256']
                citations.append(value)
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    walk(review)
    contexts={(d['announcement_id'],r['page']) for d in review['unique_documents'] for r in d['full_context']}
    assert len(contexts)==33
    visual=json.loads((PUB/'visual_manifest.json').read_text())
    assert visual['source_render_manifest_sha256']==sha(PUB/'render_manifest.json')
    assert {(r['announcement_id'],r['page']) for r in visual['pages']}==contexts
    for r in visual['pages']+visual['contacts']:
        assert sha(ROOT/r['file'])==r['sha256'] and r['visually_reviewed']
    assert visual['visually_reviewed'] and not visual['external_review']
    sy,sx=review['events']
    compact=lambda ident,page:re.sub(r'\s+','',texts[ident][page-1])
    raw=compact('62512459',1)
    for literal in ['股权登记日为：2013年5月28日','除权除息日为：2012年5月29日','本次分派对象为：2012年5月28日','股息将于2012年5月29日']:
        assert literal in raw,literal
    correction=compact('62515134',1)
    assert '现更正为：' in correction and '先按每10股派0.95元' in correction
    assert not any(x in correction for x in ['2013年5月28日','2013年5月29日','2012年5月28日','2012年5月29日'])
    assert sy['literal_conflicts']==dict(section2_record_date='2013-05-28',entitled_population_date='2012-05-28',ex_date='2012-05-29',payment_date='2012-05-29')
    assert not sy['primary_dates_verified'] and all(sy['fields'][n]['value'] is None for n in ['record_date','ex_date','payment_date'])
    raw=compact('62562345',1)
    for literal in ['股票简称：山西证券','股票代码：002500','2013年6月14日','2013年6月17日','每10股派0.5元','每10股派0.475元','每10股补缴税款0.075元','每10股补缴税款0.025元']:
        assert literal in raw,literal
    assert '2013年6月17日' in compact('62562345',2)
    assert sx['primary_dates_verified'] and sx['fields']['record_date']['value']=='2013-06-14'
    for event,amounts in [(sy,['1','.95','.15','.05','0']),(sx,['.5','.475','.075','.025','0'])]:
        for field,per10 in zip(['cash_per_share','initial_net_cash_per_share','short_supplement_per_old_share','medium_supplement_per_old_share','long_supplement_per_old_share'],amounts):
            assert D(event['fields'][field]['value'])==D(per10)/10
        assert not event['settlement_qualified']
    assert sx['fields']['bonus_per_share']['value'] is sx['fields']['transfer_per_share']['value'] is None
    assert not review['new_settlement_candidates'] and len(review['date_overlays'])==1
    assert review['date_overlays'][0]==dict(symbol='sz002500',ex_date='2013-06-17',record_date='2013-06-14',source_id='62562345')
    result=dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY',file_records=11,unique_documents=6,unique_pages=33,
        exact_citations=len(citations),visually_reviewed_pages=33,visual_contact_sheets=9,external_review=False,
        date_overlays=review['date_overlays'],settlement_candidates=[],unknown_share_zero_fields=2,
        original_siyuan_date_conflict_preserved=True,correction_changes_only_initial_net=True,
        contemporaneous_shanxi_identity_verified=True,new_replay_run=False,qualified_win_rate=None,
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'source_review.json',PUB/'visual_manifest.json']})
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':run()
