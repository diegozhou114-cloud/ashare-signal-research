"""Record completed v46 review; source terms stay separate from derived terms."""
from datetime import datetime, timezone
import json
import subprocess

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v46'
CHAIN_METHOD = 'EXPLICIT_PLAN_ZERO_WITH_UNAMENDED_ADOPTION_AND_MATCHING_IMPLEMENTATION'
PRELIMINARY = {'62241273', '62365748'}

def record():
    for name, commit in [('research/asr_v46_source_review_plan.json','2fe5757'),
                         ('research/asr_v46_settlement_supplement.json','2fe5757'),
                         ('research/asr_v46_supplement_pages.json','9fe7f3c')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        for p,h in json.loads((ROOT/name).read_text()).get('input_sha256',{}).items():
            assert sha(ROOT/p) == h,p
    transcription = json.loads((ROOT/'research/asr_v46_term_transcription.json').read_text())
    spec = json.loads((ROOT/'research/asr_v46_primary_batch.json').read_text())
    docs = json.loads((PUB/'documents.json').read_text())
    supplement = json.loads((PUB/'supplement/documents.json').read_text())
    lookup = {d['announcement_id']:d for d in docs+supplement}
    assert len(lookup) == 38

    def cite(ident,page,quote=None):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        a,b = 0,len(raw)
        if quote is not None:
            positions = [i for i,c in enumerate(raw) if not c.isspace()]
            normalized,needle = ''.join(raw[i] for i in positions),''.join(quote.split())
            assert normalized.count(needle) == 1,(ident,page,quote)
            start = normalized.index(needle)
            a,b = positions[start],positions[start+len(needle)-1]+1
        return dict(announcement_id=ident,source_file=d['source_file'],source_sha256=d['source_sha256'],
                    page=page,start=a,end=b,quote=raw[a:b])

    events = []
    for t,e in zip(transcription['events'],spec['events']):
        ident = t['implementation_source_id']; d = lookup[ident]
        assert (t['index'],t['symbol']) == (e['index'],e['symbol'])
        assert d['symbol'] == e['symbol'] and '实施' in d['title']
        refs = [cite(ident,p['page']) for p in d['pages']]
        groups = {g:{k:dict(value=v,status='SOURCE_TRANSCRIBED_CONTEXT_ONLY' if v is not None else 'UNKNOWN',
                    evidence=refs if v is not None else []) for k,v in t[g].items()} for g in ['fields','tax_terms']}
        if t['primary_dates_verified']:
            assert t['fields']['ex_date'] == e['ex_date']
            assert d['published_date'] <= t['fields']['record_date'] < e['ex_date']
        events.append(dict(index=e['index'],symbol=e['symbol'],ex_date=e['ex_date'],announcement_date=d['published_date'],
            implementation_source_id=ident,**groups,context_evidence=refs,
            **{k:t[k] for k in ['primary_dates_verified','identity_conflict','date_conflict','review_notes']},
            issuer_terms_complete=False,cash_adapter_ready=False,mixed_adapter_ready=False,
            account_deduction_verified=False,new_share_tax_acquisition_rule='UNKNOWN'))
    visual = []
    for prefix,expected in [('',set(transcription['visually_reviewed_pages'])),
            ('supplement/',{k+'-'+str(p) for k,ps in transcription['supplementary_reviewed_pages'].items() for p in ps})]:
        renders = json.loads((PUB/(prefix+'render_manifest.json')).read_text())['pages']
        assert {r['announcement_id']+'-'+str(r['page']) for r in renders} == expected
        for r in renders:
            assert sha(ROOT/r['file']) == r['sha256']
            assert r['source_sha256'] == lookup[r['announcement_id']]['source_sha256']
        visual += [r|dict(text_reviewed=True,visually_reviewed=True,scope='TARGETED_SUPPLEMENT' if prefix else 'FULL_PRIMARY') for r in renders]
    assert len(visual) == 114
    write_new(PUB/'visual_manifest.json',visual)
    write_new(PUB/'source_review.json',dict(phase='v46-complete-primary-source-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(),reviewer='Codex; same-agent visual review, not external approval',
        source_review_plan_commit='2fe5757',transcription_sha256=sha(ROOT/'research/asr_v46_term_transcription.json'),
        visual_review_method=transcription['visual_review_method'],visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        events=events,documents=[dict(announcement_id=d['announcement_id'],symbol=d['symbol'],title=d['title'],
            published_date=d['published_date'],source_file=d['source_file'],source_sha256=d['source_sha256'],pages=len(d['pages']),
            role='PRELIMINARY_DISCLOSURE' if d['announcement_id'] in PRELIMINARY else 'IMPLEMENTATION',
            all_pages_text_and_visual_reviewed=True,used_for_execution_dates=d['announcement_id'] not in PRELIMINARY|{'62512358','62512459'},
            context_evidence=[cite(d['announcement_id'],p['page']) for p in d['pages']]) for d in docs],
        documents_reviewed=30,pages_reviewed=86,primary_date_sets_usable=26,identity_conflicts=1,date_conflicts=1,
        qualified_win_rate=None,new_replay_run=False,new_pnl_computed=False))
    approved = []
    for index,annual,table,agm,bonus,transfer,meeting,quotes in [
        (0,'62336184',39,'62476022','0','0.9989711','2013-05-09',
         ['每10股送红股数（股）0','每10股派息数（元）（含税）1.80','每10股转增数（股）10']),
        (1,'62313260',29,'62423374','1','0','2013-04-24',['2012年10 2.00 0']),
        (2,'62285271',26,'62411622','0','0','2013-04-23',
         ['每10股送红股数（股）0','每10股派息数（元）（含税）0.4','每10股转增数（股）0'])]:
        e = events[index]
        assert lookup[annual]['symbol'] == lookup[agm]['symbol'] == e['symbol']
        assert lookup[annual]['published_date'] <= meeting <= lookup[agm]['published_date'] <= e['fields']['record_date']['value']
        approved.append(dict(index=index,symbol=e['symbol'],ex_date=e['ex_date'],annual_source_id=annual,
            table_pdf_page=table,adoption_source_id=agm,meeting_date=meeting,bonus_per_share=bonus,transfer_per_share=transfer,
            planned_transfer_per_share='1' if index==0 else transfer,
            actual_implementation_adjustment=index==0,zero_method=CHAIN_METHOD,evidence=dict(
                annual_context=[cite(annual,p) for p in transcription['supplementary_reviewed_pages'][annual]],
                explicit_row=[cite(annual,table,q) for q in quotes],
                adoption_context=[cite(agm,p['page']) for p in lookup[agm]['pages']],
                implementation_context=e['context_evidence']),
            annual_blank_is_zero=False,new_share_tax_age_verified=False,actual_broker_receipts_verified=False,
            settlement_candidate=index in [0,2],
            approval_notes='3 unrelated added AGM proposals retained; no changed/rejected proposals. Actual option-adjusted transfer replaces plan1 only for transfer coefficient; bonus remains explicit0.' if index==0 else 'Same-year adopted plan and matching implementation; missing execution clocks remain unknown.'))
    write_new(PUB/'supplement/source_review.json',dict(phase='v46-targeted-approved-chain-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(),registration_commit='2fe5757',events=approved,
        implementation_table_zeros=[],derived_cash_supplements=[],laws=[],
        documents=[dict(announcement_id=d['announcement_id'],source_file=d['source_file'],source_sha256=d['source_sha256'],
            published_date=d['published_date'],extracted_pages=len(d['pages']),reused_prior_source=d['reused_prior_source'],
            reviewed_pdf_pages=transcription['supplementary_reviewed_pages'][d['announcement_id']],
            all_pages_text_and_visual_reviewed=len(transcription['supplementary_reviewed_pages'][d['announcement_id']])==len(d['pages'])) for d in supplement],
        unresolved_supplementary_events=[dict(index=1,reason='Precise credit date unknown; listing is not credit'),
            dict(index=3,reason='Annual/adoption issuer and plan corroboration does not cure implementation code conflict')],
        targeted_pages_reviewed=28,new_targeted_pages_reviewed=15,reused_prior_reviewed_pages=13,
        extracted_pages=678,annual_reports_fully_visually_reviewed=False,
        anomalies=['大北农原计划转增1，实施实际0.9989711；单账户碎股分配未知，不取整',
                   '天士力实施称决议2012-04-25；未以上市日猜测记股日',
                   '光正实施002528与目录002524冲突；年报和决议未解除执行身份冲突'],
        qualified_win_rate=None,new_replay_run=False))
    print('RECORDED30 primary PDFs/86 pages;8 supplement PDFs/28 targeted pages;26 usable date sets')


if __name__=='__main__':
    record()
