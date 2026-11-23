"""Re-extract147 pages and verify selected citations, images and source-only limits."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v52'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run():
    for commit, name in [('12196ac', 'research/asr_v52_collection_plan.json'),
                         ('b1e0667', 'research/asr_v52_source_review_plan.json')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
        for path, digest in saved(name)['input_sha256'].items():
            assert sha(ROOT/path) == digest, path
    plan = saved('research/asr_v52_source_review_plan.json')
    review = saved('reports_v3/asr_v52/source_review.json')
    docs = {d['announcement_id']: d for d in saved('reports_v3/asr_v52/documents.json')}
    assert set(docs) == {'63778960', '63778961'}
    texts = {}
    for ident, d in docs.items():
        assert d['source_available'] and sha(ROOT/d['source_file']) == d['source_sha256']
        raw = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw == [p['text'] for p in d['pages']]
        texts[ident] = raw
    assert sum(map(len, texts.values())) == 147
    selected = {(d['announcement_id'], p) for d in plan['unique_documents'] for p in d['review_pages']}
    contexts = {(d['announcement_id'], r['page']) for d in review['unique_documents'] for r in d['selected_page_context']}
    assert contexts == selected and len(contexts) == 66
    citations = []

    def walk(value):
        if isinstance(value, dict):
            if 'quote' in value:
                ident = value['announcement_id']
                raw = texts[ident][value['page']-1]
                assert value['quote'] and raw[value['start']:value['end']] == value['quote']
                assert (ident, value['page']) in selected
                assert value['source_file'] == docs[ident]['source_file']
                assert value['source_sha256'] == docs[ident]['source_sha256']
                citations.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(review)
    visual = saved('reports_v3/asr_v52/visual_manifest.json')
    original = saved(visual['source_render_manifest'])
    assert sha(ROOT/visual['source_render_manifest']) == visual['source_render_manifest_sha256']
    assert original['visually_reviewed'] is False
    assert all(r['visually_reviewed'] is False for r in original['pages'])
    assert all('visually_reviewed' not in r for r in original['contacts'])
    assert visual['visually_reviewed'] and not visual['external_review'] and not visual['full_pdf_human_review']
    assert {(r['announcement_id'], r['page']) for r in visual['pages']} == selected
    assert {(r['announcement_id'], r['page']) for c in visual['contacts'] for r in c['pages']} == selected
    assert len(visual['pages']) == 66 and len(visual['contacts']) == 17
    for row in visual['pages']+visual['contacts']:
        assert row['visually_reviewed'] and sha(ROOT/row['file']) == row['sha256']
    for key in ['pages', 'contacts']:
        assert [{k: v for k, v in r.items() if k != 'visually_reviewed'} for r in visual[key]] == [
            {k: v for k, v in r.items() if k != 'visually_reviewed'} for r in original[key]]
    compact = lambda ident, page: re.sub(r'\s+', '', texts[ident][page-1])
    for ident, p in [('63778960', 24), ('63778961', 23)]:
        raw = compact(ident, p)
        assert '公司已于2013年6月实施了2012年度利润分配方案' in raw
        assert '2012年00.5076,664,475' in raw and '342,009,425.1226.37' in raw
    all_text = ''.join(''.join(raw.split()) for pages in texts.values() for raw in pages)
    date_literals = ['2012年6月17日', '2012年6月18日', '2013年6月17日', '2013年6月18日']
    assert not any(t in all_text for t in date_literals)
    assert '556,300,000.00' in compact('63778960', 106) and '631,354,500.00' in compact('63778960', 106)
    assert '597,499,671.52' in compact('63778960', 52) and '355,612,516.11' in compact('63778960', 53)
    assert sha(ROOT/review['inherited_source_review']) == review['inherited_source_review_sha256']
    prior = saved(review['inherited_source_review'])['events'][0]
    event = review['event']
    assert event['carried_canonical_fields'] == {k: v['value'] for k, v in prior['fields'].items()}
    assert event['literal_dates'] == prior['literal_dates']
    for k in ['record_date', 'ex_date', 'bonus_per_share', 'transfer_per_share']:
        assert event['carried_canonical_fields'][k] is None
    assert event['annual_plan']['bonus_per_share'] == event['annual_plan']['transfer_per_share'] == '0'
    assert not event['annual_plan']['execution_qualified']
    for k in ['exact_record_or_ex_dates_supplied', 'explicit_repair_of_62837657', 'primary_dates_verified',
              'settlement_qualified', 'actual_broker_payment_proven', 'eligible_as_june2013_signal']:
        assert event[k] is False
    assert review['public_revised_annual_lead_closed'] and not review['global_absence_of_correction_proven']
    assert len(review['prior_unretrieved_revisions_remaining']) == 2
    assert not review['date_overlays'] and not review['new_settlement_candidates'] and not review['new_replay_run']
    assert review['qualified_win_rate'] is review['whole_history_net_metrics'] is None
    result = dict(status='PASS_REVISED_SOURCE_CONFLICT_PRESERVED', unique_documents=2,
        full_pdf_pages_machine_reextracted=147, selected_text_and_visual_pages=66,
        other_pages_not_human_reviewed=81, exact_citations=len(citations), visual_contact_sheets=17,
        cross_document_date_conflict_preserved=True, annual_zeros_remain_plan_scoped=True,
        public_revised_annual_lead_closed=True, prior_unretrieved_revisions_remaining=2,
        date_overlays=[], settlement_candidates=[], new_market_replay=False, external_review=False,
        qualified_win_rate=None, whole_history_net_metrics=None,
        input_sha256={str(p.relative_to(ROOT)): sha(p) for p in [PUB/'source_review.json', PUB/'visual_manifest.json']})
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    run()
