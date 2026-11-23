"""Freeze completed primary review and separately scoped approved-plan evidence.

Full-page context references retain investor scope and conflicting text. They
are source locations, not a claim that every numeric field is executable.
"""
from datetime import datetime, timezone
import json
import subprocess

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v44'


def record():
    for name in ['research/asr_v44_source_review_plan.json', 'research/asr_v44_settlement_supplement.json']:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', 'db8816a:'+name], cwd=ROOT)
        for p, h in json.loads((ROOT/name).read_text())['input_sha256'].items():
            assert sha(ROOT/p) == h, p
    transcription = json.loads((ROOT/'research/asr_v44_term_transcription.json').read_text())
    spec = json.loads((ROOT/'research/asr_v44_primary_batch.json').read_text())
    docs = json.loads((PUB/'documents.json').read_text())
    supplement = json.loads((PUB/'supplement/documents.json').read_text())
    lookup = {d['announcement_id']: d for d in docs+supplement}
    assert len(lookup) == 37

    def cite(ident, page, quote=None):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        if quote is None:
            a, b = 0, len(raw)
        else:
            positions = [i for i, c in enumerate(raw) if not c.isspace()]
            normalized, needle = ''.join(raw[i] for i in positions), ''.join(quote.split())
            assert normalized.count(needle) == 1, (ident, page, quote)
            start = normalized.index(needle)
            a, b = positions[start], positions[start+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=a, end=b, quote=raw[a:b])

    events = []
    for t, e in zip(transcription['events'], spec['events']):
        ident = t['implementation_source_id']
        d = lookup[ident]
        assert (t['index'], t['symbol']) == (e['index'], e['symbol'])
        assert d['symbol'] == e['symbol'] and '实施' in d['title']
        refs = [cite(ident, p['page']) for p in d['pages']]
        groups = {group: {k: dict(value=v, status='SOURCE_TRANSCRIBED_CONTEXT_ONLY' if v is not None else 'UNKNOWN',
                                 evidence=refs if v is not None else []) for k, v in t[group].items()}
                  for group in ['fields', 'tax_terms']}
        if t['primary_dates_verified']:
            assert groups['fields']['ex_date']['value'] == e['ex_date']
            assert d['published_date'] <= groups['fields']['record_date']['value'] < e['ex_date']
        events.append(dict(index=e['index'], symbol=e['symbol'], ex_date=e['ex_date'],
            announcement_date=d['published_date'], implementation_source_id=ident, **groups,
            context_evidence=refs, primary_dates_verified=t['primary_dates_verified'],
            identity_conflict=t['identity_conflict'], date_conflict=t['date_conflict'],
            review_notes=t['review_notes'], issuer_terms_complete=False,
            cash_adapter_ready=False, mixed_adapter_ready=False, account_deduction_verified=False,
            new_share_tax_acquisition_rule='UNKNOWN'))

    reviewed_docs = [dict(announcement_id=d['announcement_id'], symbol=d['symbol'], title=d['title'],
        published_date=d['published_date'], source_file=d['source_file'], source_sha256=d['source_sha256'],
        pages=len(d['pages']), role='PRELIMINARY_DISCLOSURE' if d['announcement_id'] == '62278185' else 'IMPLEMENTATION',
        all_pages_text_and_visual_reviewed=True,
        used_for_execution_dates=d['announcement_id'] not in ['62278185', '62512358', '62512459'],
        context_evidence=[cite(d['announcement_id'], p['page']) for p in d['pages']]) for d in docs]
    visual = []
    for prefix, expected in [('', set(transcription['visually_reviewed_pages'])),
                             ('supplement/', {k+'-'+str(p) for k, pages in transcription['supplementary_reviewed_pages'].items() for p in pages})]:
        renders = json.loads((PUB/(prefix+'render_manifest.json')).read_text())['pages']
        assert {r['announcement_id']+'-'+str(r['page']) for r in renders} == expected
        for r in renders:
            assert sha(ROOT/r['file']) == r['sha256']
            assert r['source_sha256'] == lookup[r['announcement_id']]['source_sha256']
        visual += [r | dict(text_reviewed=True, visually_reviewed=True, scope='TARGETED_SUPPLEMENT' if prefix else 'FULL_PRIMARY') for r in renders]
    assert len(visual) == 112
    write_new(PUB/'visual_manifest.json', visual)
    write_new(PUB/'source_review.json', dict(phase='v44-complete-primary-source-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), reviewer='Codex; same-agent source review, not external approval',
        source_review_plan_commit='db8816a', transcription_sha256=sha(ROOT/'research/asr_v44_term_transcription.json'),
        visual_review_method=transcription['visual_review_method'], visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        events=events, documents=reviewed_docs, documents_reviewed=29, pages_reviewed=86,
        primary_date_sets_usable=26, identity_conflicts=1, date_conflicts=1,
        qualified_win_rate=None, new_replay_run=False, new_pnl_computed=False))

    # Plan tables are only certified through same-year unamended shareholder
    # adoption plus the matching implementation. Blank cells remain blank.
    chains = [
        (0, '62365037', 20, '62468773', '0', '0', '2013-05-07'),
        (1, '62365420', 28, '62479192', '0', '0.5', '2013-05-10'),
        (2, '62415007', 36, '62498097', '0', '0', '2013-05-16'),
        (3, '62278139', 29, '62374752', '0', '0.2', '2013-04-17')]
    approved = []
    for index, annual, table, agm, bonus, transfer, meeting in chains:
        e = events[index]
        assert lookup[annual]['symbol'] == lookup[agm]['symbol'] == e['symbol']
        assert lookup[annual]['published_date'] <= meeting <= lookup[agm]['published_date'] <= e['fields']['record_date']['value']
        refs = dict(annual_context=[cite(annual, p) for p in transcription['supplementary_reviewed_pages'][annual]],
                    adoption_context=[cite(agm, p['page']) for p in lookup[agm]['pages']],
                    implementation_context=e['context_evidence'])
        if index == 0:
            refs['explicit_zero'] = [cite(agm, 2, '不送股不转增')]
            zero_method = 'EXPLICIT_APPROVED_NEGATIVE'
        else:
            refs['explicit_zero'] = [cite(annual, table, '每10股送红股数（股）0')]
            if index == 2:
                refs['explicit_zero'].append(cite(annual, table, '每10股转增数（股）0'))
            zero_method = 'EXPLICIT_PLAN_ZERO_WITH_UNAMENDED_ADOPTION_AND_MATCHING_IMPLEMENTATION'
        approved.append(dict(index=index, symbol=e['symbol'], ex_date=e['ex_date'],
            annual_source_id=annual, table_pdf_page=table, adoption_source_id=agm, meeting_date=meeting,
            bonus_per_share=bonus, transfer_per_share=transfer, zero_method=zero_method, evidence=refs,
            annual_blank_is_zero=False, new_share_tax_age_verified=False, actual_broker_receipts_verified=False))
    write_new(PUB/'supplement/source_review.json', dict(phase='v44-targeted-approved-plan-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), registration_commit='db8816a', events=approved,
        documents=[dict(announcement_id=d['announcement_id'], source_file=d['source_file'], source_sha256=d['source_sha256'],
            published_date=d['published_date'], extracted_pages=len(d['pages']),
            reviewed_pdf_pages=transcription['supplementary_reviewed_pages'][d['announcement_id']],
            all_pages_text_and_visual_reviewed=len(transcription['supplementary_reviewed_pages'][d['announcement_id']]) == len(d['pages'])) for d in supplement],
        targeted_pages_reviewed=26, extracted_pages=638, annual_reports_fully_visually_reviewed=False,
        anomalies=['62415007 cover says2012-04-26 while official directory says2013-04-24; literal retained, not an execution clock',
                   '62365037 table leaves bonus/transfer cells blank; certified zeros come from62468773 AGM, not those blanks'],
        qualified_win_rate=None, new_replay_run=False))
    print('RECORDED29 primary documents/86 pages and8 supplementary documents/26 targeted pages;26 usable primary date sets')


if __name__ == '__main__':
    record()
