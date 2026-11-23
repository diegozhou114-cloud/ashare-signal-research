"""Freeze the completed 35-document review; omissions never become zero terms."""
from datetime import datetime, timezone
import json
import subprocess

from asr_inputs_v35 import write_new
from asr_reference_ingest import ROOT, sha

PUB = ROOT/'reports_v3/asr_v43'
FIELDS = ('record_date', 'ex_date', 'cash_pay_date_announced', 'gross_cash_per_share',
          'bonus_per_share', 'transfer_per_share', 'share_credit_date_announced', 'first_trading_date_announced')
TAX_FIELDS = ('announced_initial_net_cash_per_share', 'announced_short_supplement_per_old_share',
              'announced_medium_supplement_per_old_share', 'initial_withholding_rate',
              'final_short_rate', 'final_medium_rate', 'final_long_rate')
ROLES = {ident: 'SUBSEQUENT_FINANCING_ADJUSTMENT' for ident in
         ['62495209','62502622','62508823','62515689','62535980','62559485','62578926']}


def record():
    name = 'research/asr_v43_source_review_plan.json'
    raw = subprocess.check_output(['git', 'show', 'f358e41:'+name], cwd=ROOT)
    assert (ROOT/name).read_bytes() == raw
    for p,h in json.loads(raw)['input_sha256'].items():
        assert sha(ROOT/p) == h, p
    transcription = json.loads((ROOT/'research/asr_v43_term_transcription.json').read_text())
    spec = json.loads((ROOT/'research/asr_v43_primary_batch.json').read_text())
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']: d for d in docs}
    assert set(transcription['text_reviewed_document_ids']) == set(lookup) and len(lookup) == 35

    def cite(ident, page, quote):
        d = lookup[ident]
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = d['pages'][page-1]['text']
        positions = [i for i,c in enumerate(raw) if not c.isspace()]
        text, needle = ''.join(raw[i] for i in positions), ''.join(quote.split())
        assert needle and text.count(needle) == 1, (ident, page, quote)
        start = text.index(needle)
        a, b = positions[start], positions[start+len(needle)-1]+1
        return dict(announcement_id=ident, source_file=d['source_file'], source_sha256=d['source_sha256'],
                    page=page, start=a, end=b, quote=raw[a:b])

    def fields(ident, source, names):
        assert not set(source)-set(names)
        return {k: dict(value=source[k][0] if k in source else None,
                        status='SOURCE_VERIFIED_ISSUER_ONLY' if k in source else 'UNKNOWN',
                        evidence=[cite(ident, p, q) for p,q in source[k][1]] if k in source else []) for k in names}

    events = []
    assert len(transcription['events']) == len(spec['events']) == 28
    for t,e in zip(transcription['events'], spec['events']):
        ident = t['implementation_source_id']
        d = lookup[ident]
        f = fields(ident, t['fields'], FIELDS)
        assert t['index'] == e['index'] and t['symbol'] == e['symbol'] == d['symbol']
        assert ident not in ROLES and '实施' in d['title'] and '2012' in d['title']
        assert f['ex_date']['value'] == e['ex_date']
        assert d['published_date'] <= f['record_date']['value'] < e['ex_date']
        contexts = [cite(ident, p['page'], p['text']) for p in d['pages']]
        events.append(dict(index=e['index'], symbol=e['symbol'], ex_date=e['ex_date'],
            discovery_role=e['discovery_role'], announcement_date=d['published_date'], implementation_source_id=ident,
            fields=f, tax_terms=fields(ident, t['tax_terms'], TAX_FIELDS),
            context_evidence=contexts, context_scope='Complete implementation, including ordinary natural-person tax scope, rounding and excluded institutional cases; not additional inferred coefficients',
            review_notes=t['review_notes'], primary_dates_verified=True, issuer_terms_complete=False,
            missing_zero_ratios_preserved=True, cash_adapter_ready=False, mixed_adapter_ready=False,
            account_deduction_verified=False, new_share_tax_acquisition_rule='UNKNOWN',
            execution_fields_this_phase=['record_date', 'ex_date']))

    reviewed_docs = []
    for d in docs:
        ident = d['announcement_id']
        role = ROLES.get(ident, 'IMPLEMENTATION')
        related = [e['implementation_source_id'] for e in events if e['symbol'] == d['symbol']]
        assert len(related) == 1
        reviewed_docs.append(dict(announcement_id=ident, symbol=d['symbol'], title=d['title'],
            published_date=d['published_date'], source_file=d['source_file'], source_sha256=d['source_sha256'],
            url=d['url'], pages=len(d['pages']), role=role, same_event_implementation=related[0],
            used_for_execution_dates=role == 'IMPLEMENTATION', all_pages_text_and_visual_reviewed=True,
            identity_evidence=[cite(ident, 1, d['pages'][0]['text'])],
            preliminary_context_evidence=[cite(ident, p['page'], p['text']) for p in d['pages']] if role != 'IMPLEMENTATION' else [],
            later_than_record_date=d['published_date'] > next(e['fields']['record_date']['value'] for e in events if e['symbol'] == d['symbol'])))
    renders = json.loads((PUB/'render_manifest.json').read_text())['pages']
    visual = []
    expected_pages = {r['announcement_id']+'-'+str(r['page']) for r in renders}
    assert len(transcription['visually_reviewed_pages']) == len(expected_pages) == 102
    assert set(transcription['visually_reviewed_pages']) == expected_pages
    for r in renders:
        assert sha(ROOT/r['file']) == r['sha256']
        assert r['source_sha256'] == lookup[r['announcement_id']]['source_sha256']
        visual.append(r | dict(text_reviewed=True, visually_reviewed=True))
    assert len(visual) == sum(len(d['pages']) for d in docs) == 102
    write_new(PUB/'visual_manifest.json', visual)
    write_new(PUB/'source_review.json', dict(phase='v43-complete-primary-source-review',
        reviewed_at=datetime.now(timezone.utc).isoformat(), reviewer='Codex resumed review; same agent review is not external approval',
        visual_review_method=transcription['visual_review_method'],
        source_review_plan_commit='f358e41', transcription_sha256=sha(ROOT/'research/asr_v43_term_transcription.json'),
        events=events, documents=reviewed_docs, documents_reviewed=35, pages_reviewed=102,
        visual_manifest_sha256=sha(PUB/'visual_manifest.json'), no_new_adapter=True,
        correction_boundary='All7 financing adjustments retained as supplementary contexts,never execution terms.62559485 postdates record/ex;no backfilling zero ratios.62469366 contains invisible template extraction text,retained verbatim.62490856 actual adjusted coefficients take precedence over its recited preliminary proposal.',
        qualified_win_rate=None, new_replay_run=False, new_pnl_computed=False))
    print('RECORDED 28 events,35 documents,102 reviewed pages;no new settlement adapter')


if __name__ == '__main__':
    record()
