"""Re-extract every PDF and validate literal review provenance independently."""
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v43'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    for name,commit in [('research/asr_v43_primary_batch.json', '2b90695'),
                        ('research/asr_v43_source_review_plan.json', 'f358e41')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
        for p,h in json.loads((ROOT/name).read_text())['input_sha256'].items():
            assert sha(ROOT/p) == h, p
    docs = json.loads((PUB/'documents.json').read_text())
    review = json.loads((PUB/'source_review.json').read_text())
    spec = json.loads((ROOT/'research/asr_v43_primary_batch.json').read_text())
    texts, refs, page_count = {}, [], 0
    assert sha(ROOT/'research/asr_v43_term_transcription.json') == review['transcription_sha256']
    for d,r in zip(docs, review['documents']):
        assert d['announcement_id'] == r['announcement_id'] and d['symbol'] == r['symbol']
        assert sha(ROOT/d['source_file']) == r['source_sha256'] == d['source_sha256']
        raw = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw == [p['text'] for p in d['pages']]
        assert d['symbol'][2:] in ''.join(raw[0].split())
        assert r['all_pages_text_and_visual_reviewed']
        # Financing titles can also contain 实施; membership,not that substring,defines role.
        implementations = {e['implementation_source_id'] for e in review['events']}
        assert r['used_for_execution_dates'] == (d['announcement_id'] in implementations)
        assert r['role'] == ('IMPLEMENTATION' if d['announcement_id'] in implementations else 'SUBSEQUENT_FINANCING_ADJUSTMENT')
        refs += r['identity_evidence']+r['preliminary_context_evidence']
        texts[d['announcement_id']] = raw
        page_count += len(raw)
    unknown, term_refs = 0, 0
    assert len(docs) == len(review['documents']) == 35 and len(review['events']) == len(spec['events']) == 28
    for s,e in zip(spec['events'], review['events']):
        assert (s['index'],s['symbol'],s['ex_date']) == (e['index'],e['symbol'],e['ex_date'])
        ident = e['implementation_source_id']
        d = next(d for d in docs if d['announcement_id'] == ident)
        assert d['symbol'] == e['symbol'] and '实施' in d['title'] and '2012' in d['title']
        assert d['published_date'] <= e['fields']['record_date']['value'] < e['ex_date']
        assert e['fields']['ex_date']['value'] == e['ex_date']
        assert not e['cash_adapter_ready'] and not e['mixed_adapter_ready']
        assert e['fields']['bonus_per_share']['value'] == {13:'0.2',20:'1'}.get(e['index'])
        for group in ['fields', 'tax_terms']:
            for name,f in e[group].items():
                if f['value'] is None:
                    assert f == dict(value=None,status='UNKNOWN',evidence=[])
                    unknown += 1
                else:
                    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_ONLY' and f['evidence']
                    assert all(r['announcement_id'] == ident for r in f['evidence'])
                    refs += f['evidence']; term_refs += len(f['evidence'])
        refs += e['context_evidence']
    for r in refs:
        raw = texts[r['announcement_id']][r['page']-1]
        assert 0 <= r['start'] < r['end'] <= len(raw)
        assert raw[r['start']:r['end']] == r['quote']
        assert ''.join(raw.split()).count(''.join(r['quote'].split())) == 1
        assert sha(ROOT/r['source_file']) == r['source_sha256']
    by_index = {e['index']:e for e in review['events']}
    assert by_index[2]['fields']['bonus_per_share']['value'] is None
    assert by_index[2]['fields']['transfer_per_share']['value'] is None
    assert next(d for d in review['documents'] if d['announcement_id']=='62559485')['later_than_record_date']
    assert by_index[27]['fields']['gross_cash_per_share']['value'] == '0.2999843'
    assert by_index[27]['fields']['transfer_per_share']['value'] == '0.9999477'
    assert by_index[21]['tax_terms']['announced_initial_net_cash_per_share']['value'] == '0.08017'
    assert by_index[20]['tax_terms']['announced_initial_net_cash_per_share']['value'] == '0.14'
    transcription = json.loads((ROOT/'research/asr_v43_term_transcription.json').read_text())
    assert set(transcription['text_reviewed_document_ids']) == set(texts)
    assert len(transcription['visually_reviewed_pages']) == page_count == 102
    assert set(transcription['visually_reviewed_pages']) == {k+'-'+str(i+1) for k,v in texts.items() for i in range(len(v))}
    original = json.loads((PUB/'render_manifest.json').read_text())
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    assert sha(PUB/'visual_manifest.json') == review['visual_manifest_sha256']
    assert not original['visually_reviewed'] and len(visual) == page_count == 102
    assert {(r['announcement_id'],r['page']) for r in visual} == {(k,i+1) for k,v in texts.items() for i in range(len(v))}
    for old,new in zip(original['pages'], visual):
        assert old | dict(text_reviewed=True,visually_reviewed=True) == new
        assert sha(ROOT/new['file']) == new['sha256']
        assert (ROOT/new['file']).read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
    result = dict(status='PASS_SOURCE_PROVENANCE_ONLY', documents=35, pdf_pages_reextracted=page_count,
        exact_term_quotes=term_refs, all_exact_quotes=len(refs), reviewed_page_hashes=len(visual),
        unknown_fields_preserved=unknown, zero_bonus_ratios_inferred=0, new_actions_adapted=0,
        visual_scope='Completed initial visual review recorded; verification checks hashes,not a second visual review',
        source_review_sha256=sha(PUB/'source_review.json'), visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        qualified_win_rate=None, new_replay_run=False)
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    verify()
