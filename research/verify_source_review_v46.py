"""Independently re-extract sources, literal table cells and scoped arithmetic."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from decimal import Decimal as D

from bs4 import BeautifulSoup
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v46'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm(s):
    return ''.join(s.split())


def verify():
    for name,commit in [('research/asr_v46_primary_batch.json','7720ad4'),
                        ('research/asr_v46_source_review_plan.json','2fe5757'),
                        ('research/asr_v46_settlement_supplement.json','2fe5757'),
                        ('research/asr_v46_supplement_pages.json','9fe7f3c')]:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        for p,h in json.loads((ROOT/name).read_text()).get('input_sha256',{}).items():
            assert sha(ROOT/p)==h,p
    docs=json.loads((PUB/'documents.json').read_text())
    extra=json.loads((PUB/'supplement/documents.json').read_text())
    review=json.loads((PUB/'source_review.json').read_text())
    supp=json.loads((PUB/'supplement/source_review.json').read_text())
    trans=json.loads((ROOT/'research/asr_v46_term_transcription.json').read_text())
    assert sha(ROOT/'research/asr_v46_term_transcription.json')==review['transcription_sha256']
    texts,sources={},{}
    for d in docs+extra:
        ident=d['announcement_id']
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw==[p['text'] for p in d['pages']],ident
        texts[ident],sources[ident]=raw,d
    assert len(docs)==30 and len(extra)==8
    assert sum(map(len,texts.values()))==764
    assert sum(len(texts[d['announcement_id']]) for d in docs)==86
    requests=json.loads((PUB/'supplement/requests.json').read_text())
    targets=json.loads((ROOT/'research/asr_v46_settlement_supplement.json').read_text())['documents']
    assert len(requests)==4 and len(targets)==8
    by_id={d['announcement_id']:d for d in extra}
    for target in targets:
        d=by_id[target['announcement_id']]
        if target.get('reuse_source'):
            old=next(x for x in json.loads((ROOT/target['reuse_source']['documents']).read_text())
                     if x['announcement_id']==target['announcement_id'])
            assert d['reused_prior_source'] and not d['new_http_request']
            assert d['source_file']==old['source_file'] and d['source_sha256']==old['source_sha256']
            assert d['pages']==old['pages']
        else:
            req=next(r for r in requests if r['key']==['GET',target['url'],None])
            assert not d['reused_prior_source'] and d['new_http_request']
            assert req['state']=='RESPONSE' and req['status_code']==200
            assert req['file']==d['source_file'] and req['sha256']==d['source_sha256']
            assert req['bytes']==(ROOT/req['file']).stat().st_size
    refs=[]; unknown=0
    preliminary={'62241273','62365748'}
    for d in review['documents']:
        ident=d['announcement_id']; header=norm(texts[ident][0])
        assert d['all_pages_text_and_visual_reviewed']
        if ident=='62512358':
            assert '002528' in header and '光正钢结构股份有限公司' in header
            assert sources[ident]['symbol']=='sz002524'
        elif ident in preliminary:
            assert '独立董事' in header and '独立意见' in header
            assert {'62241273':'莱宝','62365748':'鱼跃'}[ident] in header
        else:
            assert sources[ident]['symbol'][2:] in header,(ident,'issuer header')
        assert d['used_for_execution_dates']==(ident not in preliminary|{'62512358','62512459'})
        assert d['role']==('PRELIMINARY_DISCLOSURE' if ident in preliminary else 'IMPLEMENTATION')
        refs+=d['context_evidence']
    for e,t in zip(review['events'],trans['events']):
        assert (e['index'],e['symbol'])==(t['index'],t['symbol'])
        for group in ['fields','tax_terms']:
            for key,f in e[group].items():
                assert f['value']==t[group][key]
                if f['value'] is None:
                    assert f==dict(value=None,status='UNKNOWN',evidence=[]);unknown+=1
                else:
                    assert f['status']=='SOURCE_TRANSCRIBED_CONTEXT_ONLY' and f['evidence']
                    refs+=f['evidence']
        assert e['primary_dates_verified']==(e['index'] not in [3,4])
        if e['primary_dates_verified']:
            f=e['fields']; text=norm(''.join(texts[e['implementation_source_id']]))
            assert e['announcement_date']<=f['record_date']['value']<f['ex_date']['value']==e['ex_date']
            for key in ['record_date','ex_date','cash_pay_date_announced']:
                if f[key]['value'] is None:continue
                y,m,d=map(int,f[key]['value'].split('-'))
                assert re.search(fr'{y}年0?{m}月0?{d}日',text),(e['index'],key)
        refs+=e['context_evidence']
    assert [e['index'] for e in supp['events']]==[0,1,2]
    for e in supp['events']:
        i=e['index'];annual=norm(texts[e['annual_source_id']][e['table_pdf_page']-1])
        agm=norm(''.join(texts[e['adoption_source_id']]))
        assert sources[e['annual_source_id']]['symbol']==sources[e['adoption_source_id']]['symbol']==e['symbol']
        assert sources[e['annual_source_id']]['published_date']<=e['meeting_date']<=sources[e['adoption_source_id']]['published_date']<=review['events'][i]['fields']['record_date']['value']
        if i==1:
            assert '2012年102.000' in annual
            assert '没有否决或修改议案' in agm
        else:
            assert '每10股送红股数（股）0' in annual
            assert '每10股转增数（股）'+('10' if i==0 else '0') in annual
            assert ('无变更、否决提案' if i==0 else '无增加、否决或变更提案') in agm
        assert '2012年度利润分配' in agm and ('年度报告' in agm)
        assert (e['bonus_per_share'],e['transfer_per_share'])=={0:('0','0.9989711'),1:('1','0'),2:('0','0')}[i]
        assert e['settlement_candidate']==(i in [0,2])
        if i==0:
            implementation=norm(''.join(texts['62512726']))
            assert '825,600股已行权' in implementation and '802,425,600' in implementation
            assert '股东大会增加' in agm and '关于2012年度利润分配方案的议案' in agm
            assert e['planned_transfer_per_share']=='1' and e['actual_implementation_adjustment']
        if i==2:assert '不送、转股份' in agm
        for values in e['evidence'].values():refs+=values
    assert not supp['implementation_table_zeros'] and not supp['derived_cash_supplements'] and not supp['laws']
    assert [e['index'] for e in supp['unresolved_supplementary_events']]==[1,3]
    for r in refs:
        raw=texts[r['announcement_id']][r['page']-1]
        assert raw[r['start']:r['end']]==r['quote'] and r['start']<r['end']
        assert sha(ROOT/r['source_file'])==r['source_sha256']==sources[r['announcement_id']]['source_sha256']
        assert r['source_file']==sources[r['announcement_id']]['source_file']
    visual=json.loads((PUB/'visual_manifest.json').read_text())
    assert len(visual)==114 and sha(PUB/'visual_manifest.json')==review['visual_manifest_sha256']
    expected={(d['announcement_id'],p['page']) for d in docs for p in d['pages']}
    expected|={(k,p) for k,ps in trans['supplementary_reviewed_pages'].items() for p in ps}
    assert {(r['announcement_id'],r['page']) for r in visual}==expected
    for r in visual:
        assert r['text_reviewed'] and r['visually_reviewed']
        assert sha(ROOT/r['file'])==r['sha256'] and r['source_sha256']==sources[r['announcement_id']]['source_sha256']
    assert supp['targeted_pages_reviewed']==28 and not supp['annual_reports_fully_visually_reviewed']
    for d in supp['documents']:
        assert d['reviewed_pdf_pages']==trans['supplementary_reviewed_pages'][d['announcement_id']]
        assert d['all_pages_text_and_visual_reviewed']==(len(d['reviewed_pdf_pages'])==len(texts[d['announcement_id']]))
    witnesses={
        0:[('每10股派1.798148元','0.1798148',10),('先按每10股派1.708241元','0.1708241',10),
           ('每10股补缴税款0.269721元','0.0269721',10),('每10股补缴税款0.089907元','0.0089907',10),
           ('每10股转增9.989711股','0.9989711',10)],
        2:[('每10股派0.400000元','0.04',10),('先按每10股派0.380000元','0.038',10),
           ('每10股补缴税款0.060000元','0.006',10),('每10股补缴税款0.020000元','0.002',10)],
        16:[('每10股送红股2.500000股','0.25',10),('派0.800000元','0.08',10),
            ('先按每10股派0.635000元','0.0635',10),('每10股补缴税款0.495000元','0.0495',10),
            ('每10股补缴税款0.165000元','0.0165',10),('每10股转增1.500000股','0.15',10)]}
    certified=[]
    for i,clauses in witnesses.items():
        e=review['events'][i];text=norm(''.join(texts[e['implementation_source_id']]))
        for q,v,u in clauses:
            assert norm(q) in text,(i,q)
            assert D(re.findall(r'\d+(?:\.\d+)?',q)[-1])/u==D(v)
        certified.append(dict(index=i,symbol=e['symbol'],ex_date=e['ex_date'],
            route={0:'CASH_PLUS_TRANSFER_ZERO_BONUS',2:'PURE_CASH',16:'POSITIVE_BONUS_PLUS_TRANSFER'}[i],
            literal_witnesses=[dict(quote=q,per_old_share=v,unit_shares=u) for q,v,u in clauses],
            source_review_sha256=sha(PUB/'source_review.json'),actual_broker_verified=False))
    assert review['events'][3]['identity_conflict'] and not review['events'][3]['primary_dates_verified']
    assert review['events'][4]['date_conflict'] and review['events'][4]['fields']['ex_date']['value']=='2012-05-29'
    assert review['events'][1]['fields']['share_credit_date_announced']['value'] is None
    assert review['events'][1]['tax_terms']['announced_initial_net_cash_per_share']['value']=='0.14'
    assert all(review['events'][2]['fields'][k]['value'] is None for k in ['bonus_per_share','transfer_per_share'])
    prior_visual=json.loads((ROOT/'reports_v3/asr_v45/visual_manifest.json').read_text())
    reused=[r for r in visual if r.get('reused_prior_review')]
    assert len(reused)==13 and supp['new_targeted_pages_reviewed']==15
    for r in reused:
        old=next(x for x in prior_visual if (x['announcement_id'],x['page'])==(r['announcement_id'],r['page']))
        assert all(r[k]==old[k] for k in ['file','sha256','source_sha256'])
        assert old['text_reviewed'] and old['visually_reviewed']
    for i in [0,16]:
        f=review['events'][i]['fields'];text=norm(''.join(texts[review['events'][i]['implementation_source_id']]))
        assert all(f[k]['value']=='2013-05-28' if i==0 else f[k]['value']=='2013-06-05'
                   for k in ['ex_date','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced'])
        assert '直接记入股东证券账户' in text and '起始交易日' in text
    result=dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY',primary_documents=30,primary_pages=86,
        supplementary_documents=8,supplementary_pages_reextracted=678,supplementary_pages_visually_reviewed=28,
        all_exact_references=len(refs),reviewed_page_hashes=114,unknown_fields_preserved=unknown,usable_primary_date_sets=26,
        excluded_conflicted_event_indices=[3,4],settlement_candidates=certified,table_zero_certifications=0,
        derived_cash_supplements=0,visual_scope='Initial visual review recorded;hash verification is not a second visual review',
        source_review_sha256=sha(PUB/'source_review.json'),supplement_review_sha256=sha(PUB/'supplement/source_review.json'),
        qualified_win_rate=None,new_replay_run=False)
    with (PUB/'source_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':verify()
