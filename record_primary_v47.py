"""Persist the completed visual/literal review; do not adapt settlement here."""
from datetime import datetime, timezone
import json
import subprocess

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v47'
NON_IMPLEMENTATION = {
    '62138833':'PROPOSAL_SOLICITATION', '62294348':'INDEPENDENT_DIRECTOR_OPINION',
    '62559642':'FINANCING_PRICE_ADJUSTMENT', '62569795':'FINANCING_PRICE_ADJUSTMENT'}


def record():
    name = 'research/asr_v47_source_review_plan.json'
    assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show','d6add0e:'+name],cwd=ROOT)
    plan = json.loads((ROOT/name).read_text())
    for p,h in plan['input_sha256'].items():
        assert sha(ROOT/p) == h,p
    trans = json.loads((ROOT/'research/asr_v47_term_transcription.json').read_text())
    spec = json.loads((ROOT/'research/asr_v47_primary_batch.json').read_text())
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']:d for d in docs}
    prior = json.loads((ROOT/'reports_v3/asr_v46/visual_manifest.json').read_text())
    contacts = json.loads((PUB/'contact_manifest.json').read_text())
    seen = {(p['announcement_id'],p['page']):c['file'] for c in contacts for p in c['pages']}

    def cite(ident, page):
        d = lookup[ident]
        raw = d['pages'][page-1]['text']
        assert raw.strip(), (ident,page,'empty extraction requires visual-only note')
        return dict(announcement_id=ident,source_file=d['source_file'],source_sha256=d['source_sha256'],
                    page=page,start=0,end=len(raw),quote=raw)

    events = []
    for t,e in zip(trans['events'],spec['events']):
        assert (t['index'],t['symbol']) == (e['index'],e['symbol'])
        ident = t['implementation_source_id']
        d = lookup.get(ident)
        refs = [cite(ident,p['page']) for p in d['pages']] if d else []
        assert d is None or d['symbol'] == e['symbol'] and ident not in NON_IMPLEMENTATION
        groups = {g:{k:dict(value=v,status='SOURCE_TRANSCRIBED_CONTEXT_ONLY' if v is not None else 'UNKNOWN',
                     evidence=refs if v is not None else []) for k,v in t[g].items()} for g in ['fields','tax_terms']}
        if t['primary_dates_verified']:
            assert t['fields']['ex_date'] == e['ex_date']
            assert d['published_date'] <= t['fields']['record_date'] < e['ex_date']
        events.append(dict(index=e['index'],symbol=e['symbol'],ex_date=e['ex_date'],
            announcement_date=d['published_date'] if d else None,implementation_source_id=ident,**groups,
            context_evidence=refs,**{k:t[k] for k in ['primary_dates_verified','identity_conflict','date_conflict','review_notes','review_reused']},
            literal_month_day_dates=t.get('literal_month_day_dates',{}),issuer_terms_complete=False,
            cash_adapter_ready=False,mixed_adapter_ready=False,account_deduction_verified=False,
            new_share_tax_acquisition_rule='UNKNOWN'))
    visual = []
    for r in json.loads((PUB/'render_manifest.json').read_text())['pages']:
        ident,page = r['announcement_id'],r['page']
        assert sha(ROOT/r['file']) == r['sha256']
        assert sha(ROOT/lookup[ident]['source_file']) == r['source_sha256'] == lookup[ident]['source_sha256']
        if r['review_reused']:
            old = next(p for p in prior if (p['announcement_id'],p['page']) == (ident,page))
            assert old['text_reviewed'] and old['visually_reviewed']
            assert all(old[k] == r[k] for k in ['file','sha256','source_sha256'])
            extra = dict(new_visual_review=False)
        else:
            assert (ident,page) in seen
            extra = dict(new_visual_review=True,contact_file=seen[ident,page],contact_sha256=sha(ROOT/seen[ident,page]))
        empty = not lookup[ident]['pages'][page-1]['text'].strip()
        visual.append(r | extra | dict(text_reviewed=not empty,visually_reviewed=True,
            text_extraction_empty=empty,visual_only_scanned_page=empty,scope='FULL_PRIMARY'))
    assert len(visual) == 83 and sum(r['new_visual_review'] for r in visual) == 71
    write_new(PUB/'visual_manifest.json',visual)
    document_rows = []
    for d in docs:
        ident = d['announcement_id']
        event = next((e for e in events if e['implementation_source_id'] == ident),None)
        document_rows.append(dict(announcement_id=ident,symbol=d['symbol'],title=d['title'],
            published_date=d['published_date'],source_file=d['source_file'],source_sha256=d['source_sha256'],
            pages=len(d['pages']),role=NON_IMPLEMENTATION.get(ident,'IMPLEMENTATION'),
            visual_review_complete=True,text_review_complete=all(p['text'].strip() for p in d['pages']),
            used_for_execution_dates=bool(event and event['primary_dates_verified']),
            context_evidence=[cite(ident,p['page']) for p in d['pages'] if p['text'].strip()]))
    write_new(PUB/'source_review.json',dict(phase='v47-complete-selected-source-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(),reviewer='Codex; same-agent review, not external approval',
        source_review_plan_commit='d6add0e',transcription_sha256=sha(ROOT/'research/asr_v47_term_transcription.json'),
        visual_review_method=trans['visual_review_method'],visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        scanned_page_notes=trans['scanned_page_notes'],documents=document_rows,events=events,
        documents_reviewed=len(docs),pages_reviewed=len(visual),new_visual_pages=71,reused_visual_pages=12,
        primary_date_sets_usable=sum(e['primary_dates_verified'] for e in events),
        no_selected_implementation_indices=[23],non_normalized_month_day_indices=[5],
        new_settlement_candidates=[],new_replay_run=False,new_pnl_computed=False,qualified_win_rate=None))
    print('RECORDED31 PDFs/83 pages:71 newly reviewed,12 exact prior reviews;24 complete date sets;0 new settlement adapters')


if __name__ == '__main__':
    record()
