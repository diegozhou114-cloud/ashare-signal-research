"""Freeze literal issuer facts and unavailable documents before a market replay."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v50'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    plan = json.loads((ROOT/'research/asr_v50_source_review_plan.json').read_text())
    for path,digest in plan['input_sha256'].items():
        assert sha(ROOT/path) == digest, path
    records = json.loads((PUB/'documents.json').read_text())
    docs = {d['announcement_id']:d for d in records if d['source_available']}

    def ref(ident, page, begin=None, finish=None):
        d = docs[ident]; raw = d['pages'][page-1]['text']
        start = raw.index(begin) if begin else 0
        end = raw.index(finish,start)+len(finish) if finish else len(raw)
        return dict(announcement_id=ident,page=page,start=start,end=end,quote=raw[start:end],
                    source_file=d['source_file'],source_sha256=d['source_sha256'])

    def field(value, *evidence, reason=None):
        return dict(value=value,evidence=list(evidence),reason=reason)

    dates1 = ref('62566150',1,'●  股权登记日','●  现金红利发放日：2013 年 6 月 21 日。')
    dates2 = ref('62566150',2,'三、实施日期','五、分红派息实施办法')
    terms = ref('62566150',1,'二、利润分配方案','4、扣税说明：')
    tax = ref('62566150',2,'（1）对于个人股东','（2）对于境外合格机构投资者')
    method = [ref('62566150',2,'五、分红派息实施办法'),ref('62566150',3,finish='六、咨询联系办法')]
    approval = [ref('62431353',1,'一、会议召开和出席情况','（二）'),
                ref('62431353',2,'5 公司 2012 年度利润分配预案','6 关于'),
                ref('62431353',2,' 浙江古越龙山绍兴酒股份有限公司'),
                ref('62566150',1,'一、通过分配方案的股东大会届次和日期','二、利润分配方案')]
    share_context = [terms,ref('63014495',14),ref('63014495',60),ref('63014495',66),ref('62285798',14)]
    derived = 'Arithmetic only: gross0.10 times(final20%/10%/5% minus initial5%); not literal announced supplement coefficients or actual debits.'
    event = dict(symbol='sh600059',issuer_name='古越龙山',ex_date='2013-06-18',announcement_date='2013-06-07',
        implementation_source_id='62566150',primary_dates_verified=True,settlement_qualified=False,
        fields=dict(identity=field('600059/古越龙山',ref('62566150',1,finish='公告编号：临 2013-010')),
            approval=field(None,*approval,reason='AGM literal2012-04-19 conflicts with implementation2013-04-25; retain both, no repair.'),
            record_date=field('2013-06-17',dates1,dates2),ex_date=field('2013-06-18',dates1,dates2),
            payment_date=field('2013-06-21',dates1,dates2,*method),cash_per_share=field('0.10',terms),
            initial_net_cash_per_share=field('0.095',tax),
            short_supplement_per_old_share=field('0.015',tax,reason=derived),
            medium_supplement_per_old_share=field('0.005',tax,reason=derived),
            long_supplement_per_old_share=field('0',tax,reason=derived),
            bonus_per_share=field(None,*share_context,reason='No explicit event zero. Blank share tables and unchanged total shares do not certify zero.'),
            transfer_per_share=field(None,*share_context,reason='No explicit event zero. Blank share tables and unchanged total shares do not certify zero.')),
        literal_conflicts=dict(agm_meeting_date='2012-04-19',agm_signature_date='2013-04-25',implementation_approval_date='2013-04-25'),
        tax_scope='Individual unrestricted A-share investor; statutory final rates20%/10%/5%, initially5%; not broker reconciliation',
        supplementary_amounts_are_arithmetic_not_literal=True,
        later_context=dict(source_id='63014495',published_date='2013-08-29',evidence=[ref('63014495',10),ref('63014495',11),ref('63014495',61)],
            eligible_as_june_signal=False,actual_broker_payment_proven=False),
        correction_scope=dict(source_id='63014496',evidence=[ref('63014496',1),ref('63014496',2)],
            scope='Important-tip annual/half-year wording and consolidated income-statement format only',
            dividend_or_agm_fields_corrected=False),actual_broker_payment_proven=False)
    roles = {'62285798':'Annual summary; no explicit event share zeros',
        '62431353':'AGM resolution; literal meeting-date conflict preserved',
        '62566150':'Implementation; dates verified, share zeros unknown',
        '62848320':'Unrelated temporary working-capital use of proceeds',
        '62853509':'Supplement to working-capital use, not dividend correction',
        '63014495':'Later revised half-year report; accounting context only',
        '63014496':'Half-year wording/format revision; does not repair target fields'}
    contexts = [dict(**item,full_context=[ref(item['announcement_id'],p) for p in range(1,item['pages']+1)],
        published_date=docs[item['announcement_id']]['published_date'],url=docs[item['announcement_id']]['url'],
        role=roles[item['announcement_id']]) for item in plan['unique_documents']]
    audit = json.loads((PUB/'collection_verification.json').read_text())
    result = dict(phase='v50-literal-source-review-before-replay',reviewer='Same agent; no external review',
        source_review_plan_commit='5ae409c',file_records=len(records),unique_documents=contexts,unique_pages=109,
        rejected_document_responses=audit['rejected_document_responses'],all_selected_documents_available=False,
        global_absence_of_correction_proven=False,events=[event],new_settlement_candidates=[],
        date_overlays=[dict(symbol='sh600059',ex_date='2013-06-18',record_date='2013-06-17',source_id='62566150')],
        all_selected_available_pages_read=True,new_replay_run=False,qualified_win_rate=None,whole_history_net_metrics=None)
    render = json.loads((PUB/'render_manifest.json').read_text())
    assert len(render['pages']) == 109 and len(render['contacts']) == 28
    for row in render['pages']+render['contacts']:
        assert sha(ROOT/row['file']) == row['sha256'];row['visually_reviewed'] = True
    render.update(visually_reviewed=True,reviewer='Same agent; contact01-10 before continuation,11-28 after continuation; all109 pages',
                  external_review=False,source_render_manifest_sha256=sha(PUB/'render_manifest.json'))
    for name,value in [('source_review.json',result),('visual_manifest.json',render)]:
        with (PUB/name).open('x') as f:
            json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    print('Recorded7 PDFs,109 pages,6 rejected HTML responses,one date overlay,no settlement adaptation')


if __name__ == '__main__':run()
