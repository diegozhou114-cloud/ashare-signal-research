"""Record all available source context and preserve unresolved literal years."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v51'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    plans=[json.loads((ROOT/('research/'+name)).read_text()) for name in
           ['asr_v51_source_review_plan.json','asr_v51_followup_review_plan.json']]
    for plan in plans:
        for path,digest in plan['input_sha256'].items():assert sha(ROOT/path)==digest,path
    records=[]
    for folder in [PUB,PUB/'followup']:
        records.extend(json.loads((folder/'documents.json').read_text()))
    docs={d['announcement_id']:d for d in records if d['source_available']}

    def ref(ident,page,begin=None,finish=None):
        d=docs[ident];raw=d['pages'][page-1]['text']
        start=raw.index(begin) if begin else 0
        end=raw.index(finish,start)+len(finish) if finish else len(raw)
        return dict(announcement_id=ident,page=page,start=start,end=end,quote=raw[start:end],
                    source_file=d['source_file'],source_sha256=d['source_sha256'])

    def field(value,*evidence,reason=None):return dict(value=value,evidence=list(evidence),reason=reason)

    dates=[ref('62566620',1,'重要内容提示：','一、通过分配方案'),
           ref('62566620',2,'三、实施日期','四、分派对象')]
    conflict=ref('62837657',1,'2013 年 5 月 15 日','根据上述事项')
    terms=[ref('62566620',1,'二、分配方案'),ref('62566620',2,finish='（四）扣税说明')]
    tax=ref('62566620',2,'对于持有公司股份的个人股东','对于境外合格机构投资者')
    zero=[ref('62422223',25,'（三）公司近三年','2011 年 0 1 7'),
          ref('63773639',23,'(三)  公司近三年','2011 年 0 1 7')]
    event=dict(symbol='sh600277',issuer_name='亿利能源',distribution_year=2012,
        ex_date_candidate='2013-06-18',announcement_date='2013-06-07',signature_date='2013-06-06',
        implementation_source_id='62566620',primary_dates_verified=False,settlement_qualified=False,
        fields=dict(identity=field('600277/亿利能源',ref('62566620',1,finish='公告编号：2013-030')),
            approval_date=field('2013-05-15',ref('62495406',1,'现场会议时间：','（二）'),
                ref('62495406',2,'4 公司2012 年度利润分配方案','6 '),
                ref('62566620',1,'一、通过分配方案','二、分配方案')),
            record_date=field(None,*dates,conflict,reason='Unrepaired cross-document2013/2012 year conflict; retain literals.'),
            ex_date=field(None,*dates,conflict,reason='Unrepaired cross-document2013/2012 year conflict; retain literals.'),
            payment_date=field('2013-06-21',*dates,conflict,ref('62566620',3,'五、分配、转增股本实施办法','六、有关咨询办法')),
            cash_per_share=field('0.05',*terms),initial_net_cash_per_share=field('0.0475',tax),
            initial_withholding_rate=field('0.05',tax),
            short_supplement_per_old_share=field(None,tax,reason='Final bracket rates not enumerated here; no new statutory tax adaptation.'),
            medium_supplement_per_old_share=field(None,tax,reason='Final bracket rates not enumerated here; no new statutory tax adaptation.'),
            long_supplement_per_old_share=field(None,tax,reason='Final bracket rates not enumerated here; no new statutory tax adaptation.'),
            bonus_per_share=field(None,*zero,reason='Explicit annual plan zeros retained as plan-scoped; revised summary unavailable and implementation has no explicit zero.'),
            transfer_per_share=field(None,*zero,reason='Explicit annual plan zeros retained as plan-scoped; revised summary unavailable and implementation has no explicit zero.')),
        literal_dates=dict(implementation=dict(record_date='2013-06-17',ex_date='2013-06-18',payment_date='2013-06-21'),
                           later_issuance_recap=dict(record_date='2012-06-17',ex_date='2012-06-18',payment_date='2013-06-21')),
        annual_plan_zeros=dict(bonus_per_share='0',transfer_per_share='0',evidence=zero,execution_qualified=False),
        later_annual_context=dict(source_id='63773639',published_date='2014-04-02',
            evidence=[ref('63773639',23)],implemented_month_literal='2013-06',
            exact_record_or_ex_date_supplied=False,explicit_repair_of_62837657=False,eligible_as_june2013_signal=False),
        corrections=[dict(source_id=ident,evidence=[ref(ident,p) for p in range(1,len(docs[ident]['pages'])+1)],scope=scope,
            target_record_or_ex_date_repaired=False) for ident,scope in [
                ('62867012','2013-034 guarantee credit mix only'),
                ('62893545','2013-043 guarantee vote ratio only'),
                ('63778958','Annual financial figures;2011 profit/ratio,not distribution share zeros or target dates')]],
        ancillary_literal_conflicts=[dict(source_id='62837657',field='claimed_implementation_publication_date',
            value='2013-06-06',directory_date='2013-06-07',reason='Signature and directory publication are distinct; no silent replacement.'),
            dict(source_id='63778958',field='claimed_annual_disclosure_date',value='2013-04-02',
                 directory_date='2014-04-02',evidence=[ref('63778958',1)],reason='Literal year preserved; not used as target dividend date.')],
        actual_broker_payment_proven=False)
    roles={'62422223':'Annual2012 plan table has explicit zeros; not implemented event certification',
        '62495406':'AGM approval with consistent2013-05-15 date',
        '62566620':'Implementation: dates2013; cash and tax clauses',
        '62837657':'Later issuance-price recap with2012 record/ex years',
        '62867012':'Guarantee credit correction', '62893545':'Guarantee vote correction',
        '63773639':'Later annual summary: implementation month and plan zeros; revised version unavailable',
        '63778958':'Annual financial-data correction; does not repair target dates'}
    contexts=[dict(announcement_id=d['announcement_id'],source_file=d['source_file'],source_sha256=d['source_sha256'],
        published_date=d['published_date'],url=d['url'],pages=len(d['pages']),role=roles[d['announcement_id']],
        full_context=[ref(d['announcement_id'],p) for p in range(1,len(d['pages'])+1)]) for d in docs.values()]
    initial_audit=json.loads((PUB/'collection_verification.json').read_text())
    unavailable=[dict(announcement_id=d['announcement_id'],title=d['title'],url=d['url'],reason=d['error'])
                 for d in records if not d['source_available']]
    result=dict(phase='v51-final-source-only-review',reviewer='Same agent; no external review',
        review_plan_commits=['64b308f','7a4e0d2'],qualification_rules_commit='3b9f179',
        file_records=len(records),unique_documents=contexts,unique_pages=60,
        rejected_document_responses=initial_audit['rejected_document_responses'],unavailable_documents=unavailable,
        all_selected_documents_available=False,global_absence_of_correction_proven=False,
        events=[event],date_overlays=[],new_settlement_candidates=[],all_selected_available_pages_read=True,
        new_replay_run=False,qualified_win_rate=None,whole_history_net_metrics=None)
    manifests=[]
    for folder,count in [(PUB,35),(PUB/'followup',25)]:
        path=folder/'render_manifest.json';raw=json.loads(path.read_text())
        assert len(raw['pages'])==count
        for row in raw['pages']+raw['contacts']:
            assert sha(ROOT/row['file'])==row['sha256'];row['visually_reviewed']=True
        manifests.append(dict(source_render_manifest=str(path.relative_to(ROOT)),source_render_manifest_sha256=sha(path),**raw))
    visual=dict(visually_reviewed=True,external_review=False,reviewer='Same agent; initial contacts01-09 inherited from completed review; followup contacts01-07 reviewed in continuation',
                total_pages=60,manifests=manifests)
    for name,value in [('source_review.json',result),('visual_manifest.json',visual)]:
        with (PUB/name).open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    print('Recorded8 PDFs/60 pages; date conflict retained; zero new execution overlays or settlement candidates')


if __name__=='__main__':run()
