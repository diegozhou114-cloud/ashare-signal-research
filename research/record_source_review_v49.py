"""Record literal source facts; missing fields never become zero or repaired dates."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v49'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    plan = json.loads((ROOT/'research/asr_v49_source_review_plan.json').read_text())
    for path,digest in plan['input_sha256'].items():
        assert sha(ROOT/path) == digest, path
    records = [d for name in ['documents.json','supplement_documents.json'] for d in json.loads((PUB/name).read_text())]
    docs = {d['announcement_id']:d for d in records}

    def ref(ident, page, begin=None, finish=None):
        d = docs[ident]
        raw = d['pages'][page-1]['text']
        start = raw.index(begin) if begin else 0
        end = raw.index(finish,start)+len(finish) if finish else len(raw)
        return dict(announcement_id=ident,page=page,start=start,end=end,quote=raw[start:end],
                    source_file=d['source_file'],source_sha256=d['source_sha256'])

    def field(value, *evidence, reason=None):
        return dict(value=value,evidence=list(evidence),reason=reason)

    sy_dates = ref('62512459',1,'二、本次权益分派股权登记日','2、以下A股股东')
    sx_dates = ref('62562345',1,'二、股权登记日与除权除息日')
    sx_method = ref('62562345',2,finish='入其资金账户。')
    sy_terms = ref('62512459',1,'一、2012年权益分派方案','二、本次权益分派股权登记日')
    sx_terms = ref('62562345',1,'一、权益分派方案','二、股权登记日与除权除息日')
    correction = ref('62515134',1,'本公司于2013年5月22日','特此公告。')
    annual = ref('62423516',18,'3.13 公司利润分配及分红派息情况','4、涉及财务报告的相关事项')
    sy = dict(symbol='sz002028',issuer_name='思源电气',ex_date='2013-05-29',announcement_date='2013-05-22',
        implementation_source_id='62512459',primary_dates_verified=False,settlement_qualified=False,
        fields=dict(
            identity=field('002028/思源电气',ref('62512459',1,finish='公告编号：2013－018')),
            approval=field('2013-05-17',ref('62502740',1)),
            record_date=field(None,sy_dates,reason='Section2 says2013-05-28; entitled population says2012-05-28. No canonical repair.'),
            ex_date=field(None,sy_dates,reason='Literal2012-05-29 conflicts with2013 event candidate.'),
            payment_date=field(None,sy_dates,reason='Literal2012-05-29; correction does not change dates.'),
            cash_per_share=field('0.1',sy_terms),
            initial_net_cash_per_share=field('0.095',correction),
            short_supplement_per_old_share=field('0.015',sy_terms),
            medium_supplement_per_old_share=field('0.005',sy_terms),
            long_supplement_per_old_share=field('0',sy_terms),
            bonus_per_share=field('0',ref('62512459',2,'五、股本变动情况','六、咨询办法')),
            transfer_per_share=field('0',ref('62512459',2,'五、股本变动情况','六、咨询办法'))),
        literal_conflicts=dict(section2_record_date='2013-05-28',entitled_population_date='2012-05-28',
                              ex_date='2012-05-29',payment_date='2012-05-29'),
        correction_scope=dict(source_id='62515134',old_net_per10='0.9',corrected_net_per10='0.95',
                              date_fields_corrected=False,evidence=[correction]))
    sx = dict(symbol='sz002500',issuer_name='山西证券',ex_date='2013-06-17',announcement_date='2013-06-06',
        implementation_source_id='62562345',primary_dates_verified=True,settlement_qualified=False,
        fields=dict(
            identity=field('002500/山西证券',ref('62562345',1,finish='编号：临2013-031'),ref('62499611',1,finish='编号：临2013-025')),
            approval=field('2013-05-16',ref('62499611',1),ref('62499611',3,'4、审议通过《公司2012年度利润分配方案》','5、')),
            record_date=field('2013-06-14',sx_dates,sx_method),
            ex_date=field('2013-06-17',sx_dates),payment_date=field('2013-06-17',sx_method),
            cash_per_share=field('0.05',sx_terms,annual),initial_net_cash_per_share=field('0.0475',sx_terms),
            short_supplement_per_old_share=field('0.0075',sx_terms),
            medium_supplement_per_old_share=field('0.0025',sx_terms),long_supplement_per_old_share=field('0',sx_terms),
            bonus_per_share=field(None,sx_terms,annual,reason='No explicit zero; omission is not certified0.'),
            transfer_per_share=field(None,sx_terms,annual,reason='No explicit zero; omission is not certified0.')),
        identity_note='Contemporaneous002500 is山西证券. v47国联证券 label was incorrect; frozen old report preserved.')
    contexts = []
    for item in plan['unique_documents']:
        ident = item['announcement_id']
        contexts.append(dict(**item,full_context=[ref(ident,p) for p in range(1,item['pages']+1)],
            aliases=[{k:d[k] for k in ['channel','url','source_file','source_sha256','published_date','title']} for d in records if d['announcement_id']==ident],
            role={'62499611':'AGM approval and contemporaneous identity','62502740':'AGM approval only',
                  '62512459':'Implementation with unresolved literal year conflicts','62562345':'Implementation; dates verified, share zeros unknown',
                  '62515134':'Correction restricted to initial personal cash net','62423516':'Annual summary plan context; not explicit share zeros'}[ident]))
    result = dict(phase='v49-literal-source-review-before-replay',reviewer='Same agent; no external review',
        source_review_plan_commit='a5b2f25',file_records=len(records),unique_documents=contexts,unique_pages=33,
        events=[sy,sx],new_settlement_candidates=[],date_overlays=[dict(symbol='sz002500',ex_date='2013-06-17',record_date='2013-06-14',source_id='62562345')],
        source_channels_are_not_independent_authors=True,all_selected_pages_read=True,
        new_replay_run=False,qualified_win_rate=None,whole_history_net_metrics=None)
    render = json.loads((PUB/'render_manifest.json').read_text())
    assert len(render['pages']) == 33 and len(render['contacts']) == 9
    for row in render['pages']+render['contacts']:
        assert sha(ROOT/row['file']) == row['sha256']
        row['visually_reviewed'] = True
    render.update(visually_reviewed=True,reviewer='Same agent; contact01-06 before continuation,07-09 after continuation; all33 pages',
                  external_review=False,source_render_manifest_sha256=sha(PUB/'render_manifest.json'))
    for name,value in [('source_review.json',result),('visual_manifest.json',render)]:
        with (PUB/name).open('x') as f:
            json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    print('Recorded6 unique documents,33 pages,one date overlay,no settlement adaptation')


if __name__ == '__main__':
    run()
