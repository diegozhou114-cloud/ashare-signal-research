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
PUB=ROOT/'reports_v3/asr_v45'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm(s):
    return ''.join(s.split())


def verify():
    for name,commit in [('research/asr_v45_primary_batch.json','e8d2b07'),
                        ('research/asr_v45_source_review_plan.json','722d28d'),
                        ('research/asr_v45_settlement_supplement.json','722d28d'),
                        ('research/asr_v45_supplement_pages.json','0e5a375')]:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        for p,h in json.loads((ROOT/name).read_text()).get('input_sha256',{}).items():
            assert sha(ROOT/p)==h,p
    docs=json.loads((PUB/'documents.json').read_text())
    extra=json.loads((PUB/'supplement/documents.json').read_text())
    review=json.loads((PUB/'source_review.json').read_text())
    supp=json.loads((PUB/'supplement/source_review.json').read_text())
    trans=json.loads((ROOT/'research/asr_v45_term_transcription.json').read_text())
    assert sha(ROOT/'research/asr_v45_term_transcription.json')==review['transcription_sha256']
    texts,sources={},{}
    for d in docs+extra:
        ident=d['announcement_id']
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw==[p['text'] for p in d['pages']],ident
        texts[ident],sources[ident]=raw,d
    assert len(docs)==33 and len(extra)==8
    assert sum(map(len,texts.values()))==711
    assert sum(len(texts[d['announcement_id']]) for d in docs)==86
    requests=json.loads((PUB/'supplement/requests.json').read_text())
    targets=json.loads((ROOT/'research/asr_v45_settlement_supplement.json').read_text())['documents']
    assert len(requests)==len(targets)==8
    for req,d,target in zip(requests,extra,targets):
        assert req['state']=='RESPONSE' and req['status_code']==200
        assert req['key']==['GET',target['url'],None]
        assert req['file']==d['source_file'] and req['sha256']==d['source_sha256']
        assert req['bytes']==(ROOT/req['file']).stat().st_size
        assert d['announcement_id']==target['announcement_id']
    refs=[]; unknown=0
    preliminary={'62145772','62185098','62193150','62279765','62331730'}
    for d in review['documents']:
        ident=d['announcement_id']; header=norm(texts[ident][0])
        assert d['all_pages_text_and_visual_reviewed']
        if ident=='62512358':
            assert '002528' in header and '光正钢结构股份有限公司' in header
            assert sources[ident]['symbol']=='sz002524'
        elif ident=='62279765':
            assert '国元证券股份有限公司独立董事' in header
            assert sources[ident]['symbol']=='sz000728'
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
                y,m,d=map(int,f[key]['value'].split('-'))
                assert re.search(fr'{y}年0?{m}月0?{d}日',text),(e['index'],key)
        refs+=e['context_evidence']
    for e in supp['events']:
        i=e['index'];annual=texts[e['annual_source_id']][e['table_pdf_page']-1]
        agm=norm(''.join(texts[e['adoption_source_id']]))
        assert i in [0,1] and sources[e['annual_source_id']]['symbol']==sources[e['adoption_source_id']]['symbol']==e['symbol']
        assert all(x in norm(annual) for x in ['分红年度','每10股送红股数','每10股派息数','每10股转增数'])
        assert norm({0:'2012年 0 1.60 0',1:'2012年 10 2.00 0'}[i]) in norm(annual)
        assert '2012年度利润分配' in agm and ('年度报告全文' in agm or '年度报告及摘要' in agm)
        assert {0:'没有否决或修改提案',1:'没有否决或修改议案'}[i] in agm
        assert e['bonus_per_share']==('0' if i==0 else '1') and e['transfer_per_share']=='0'
        assert e['settlement_candidate']==(i==0)
        for values in e['evidence'].values():refs+=values
    table_expected={20:('62522361',2,2,'140,363,100','280,726,200'),21:('62522466',2,3,'560,000,000','1,120,000,000')}
    assert {e['index'] for e in supp['implementation_table_zeros']}=={20,21}
    for t in supp['implementation_table_zeros']:
        ident,hp,rp,old,new=table_expected[t['index']]
        assert t['method']=='IMPLEMENTATION_TABLE_EXPLICIT_ZERO_WITH_HEADER_AND_TOTAL_ROW'
        assert t['implementation_source_id']==ident and sources[ident]['symbol']==t['symbol']
        h,r=t['header_evidence'],t['total_row_evidence']
        assert (h['announcement_id'],h['page'],r['announcement_id'],r['page'])==(ident,hp,ident,rp)
        assert '发行新股送股公积金转股其他小计' in norm(h['quote'])
        assert norm(r['quote'])==norm(f'三、股份总数 {old} 100% 0 0 {old} 0 {old} {new} 100%')
        # Literal second new-share column is zero, with complete header and total row.
        cells=r['quote'].split()
        assert cells[4]=='0' and cells[3]=='0',cells
        assert t['literal_bonus_cell']==t['bonus_per_share']=='0'
        assert not t['blank_is_zero'] and not t['dash_is_zero']
        refs += [h,r]
    assert [e['index'] for e in supp['unresolved_supplementary_events']]==[2,3]
    laws={x['name']:x for x in supp['laws']};assert set(laws)=={'mof85'}
    law=laws['mof85'];assert sha(ROOT/law['source']['file'])==law['source']['sha256']
    body=BeautifulSoup((ROOT/law['source']['file']).read_bytes(),'html.parser').select_one('.TRS_Editor').get_text(' ',strip=True)
    assert body==law['text'] and law['text_reviewed']
    assert law['evidence']==[dict(start=0,end=len(body),quote=body)]
    for q in ['个人从公开发行和转让市场取得的上市公司股票','持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额',
              '暂减按50%计入应纳税所得额','暂减按25%计入应纳税所得额','上述所得统一适用20%的税率计征个人所得税',
              '统一暂按25%计入应纳税所得额','本通知自2013年1月1日起施行','股权登记日在2013年1月1日之后的']:
        assert q in body,q
    assert [e['index'] for e in supp['derived_cash_supplements']]==[0,23]
    for e in supp['derived_cash_supplements']:
        src=review['events'][e['index']];f=src['fields'];tax=src['tax_terms']
        text=norm(''.join(texts[src['implementation_source_id']]))
        cash=D(f['gross_cash_per_share']['value']);net=D(tax['announced_initial_net_cash_per_share']['value'])
        assert cash*D('.95')==net and D(e['initial_rate'])==D('.05')
        assert D(e['short_supplement_per_old_share'])==cash*D('.15')
        assert D(e['medium_supplement_per_old_share'])==cash*D('.05')
        assert not e['issuer_literal_supplement'] and not e['actual_broker_rounding_verified']
        if e['index']==0:
            assert '先按5%税率代扣个人所得税' in text
            assert all('实际税负为'+x+'%' in text for x in ['20','10','5'])
            assert not e['statutory_law_refs']
        else:
            assert '暂按5%的税率统一代扣代缴' in text and '财税〔2012〕85号' in text
            assert e['statutory_law_refs']==['mof85']
        refs+=e['issuer_evidence']
    for r in refs:
        raw=texts[r['announcement_id']][r['page']-1]
        assert raw[r['start']:r['end']]==r['quote'] and r['start']<r['end']
        assert sha(ROOT/r['source_file'])==r['source_sha256']==sources[r['announcement_id']]['source_sha256']
        assert r['source_file']==sources[r['announcement_id']]['source_file']
    visual=json.loads((PUB/'visual_manifest.json').read_text())
    assert len(visual)==112 and sha(PUB/'visual_manifest.json')==review['visual_manifest_sha256']
    expected={(d['announcement_id'],p['page']) for d in docs for p in d['pages']}
    expected|={(k,p) for k,ps in trans['supplementary_reviewed_pages'].items() for p in ps}
    assert {(r['announcement_id'],r['page']) for r in visual}==expected
    for r in visual:
        assert r['text_reviewed'] and r['visually_reviewed']
        assert sha(ROOT/r['file'])==r['sha256'] and r['source_sha256']==sources[r['announcement_id']]['source_sha256']
    assert supp['targeted_pages_reviewed']==26 and not supp['annual_reports_fully_visually_reviewed']
    for d in supp['documents']:
        assert d['reviewed_pdf_pages']==trans['supplementary_reviewed_pages'][d['announcement_id']]
        assert d['all_pages_text_and_visual_reviewed']==(len(d['reviewed_pdf_pages'])==len(texts[d['announcement_id']]))
    witnesses={0:[('每股税前红利金额：0.16元','0.16',1),('每股派发现金红利0.152元','0.152',1)],
        20:[('每10股派7.000000元','0.7',10),('先按每10股派6.650000元','0.665',10),('每10股补缴税款1.050000元','0.105',10),('每10股补缴税款0.350000元','0.035',10),('每10股转增10.000000股','1',10)],
        21:[('每10股派2.50元','0.25',10),('先按每10股派2.375元','0.2375',10),('每10股补缴税款0.375元','0.0375',10),('每10股补缴税款0.125元','0.0125',10),('每10股转增10股','1',10)],
        23:[('每股现金红利0.2元（含税）','0.2',1),('实际派发现金红利为每股人民币0.19元','0.19',1),('送0股,转增0股,增加0股','0',1)]}
    certified=[]
    for i,clauses in witnesses.items():
        e=review['events'][i];text=norm(''.join(texts[e['implementation_source_id']]))
        for q,v,u in clauses:
            assert norm(q) in text,(i,q)
            assert D(re.findall(r'\d+(?:\.\d+)?',q)[-1])/u==D(v)
        certified.append(dict(index=i,symbol=e['symbol'],ex_date=e['ex_date'],
            route='CASH_PLUS_TRANSFER_ZERO_BONUS' if i in [20,21] else 'PURE_CASH',
            literal_witnesses=[dict(quote=q,per_old_share=v,unit_shares=u) for q,v,u in clauses],
            source_review_sha256=sha(PUB/'source_review.json'),actual_broker_verified=False))
    assert review['events'][3]['identity_conflict'] and not review['events'][3]['primary_dates_verified']
    assert review['events'][4]['date_conflict'] and review['events'][4]['fields']['ex_date']['value']=='2012-05-29'
    assert review['events'][1]['fields']['share_credit_date_announced']['value'] is None
    assert review['events'][1]['tax_terms']['announced_initial_net_cash_per_share']['value']=='0.14'
    assert all(review['events'][2]['fields'][k]['value'] is None for k in ['bonus_per_share','transfer_per_share'])
    result=dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY',primary_documents=33,primary_pages=86,
        supplementary_documents=8,supplementary_pages_reextracted=625,supplementary_pages_visually_reviewed=26,
        all_exact_references=len(refs),reviewed_page_hashes=112,unknown_fields_preserved=unknown,usable_primary_date_sets=26,
        excluded_conflicted_event_indices=[3,4],settlement_candidates=certified,table_zero_certifications=2,
        derived_cash_supplements=2,visual_scope='Initial visual review recorded;hash verification is not a second visual review',
        source_review_sha256=sha(PUB/'source_review.json'),supplement_review_sha256=sha(PUB/'supplement/source_review.json'),
        qualified_win_rate=None,new_replay_run=False)
    with (PUB/'source_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':verify()
