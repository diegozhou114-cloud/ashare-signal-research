"""Re-extract all PDFs and audit exact citations, scope, reuse and unknowns."""
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v47'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def norm(s):
    return ''.join(s.split())


def verify():
    for name,commit in [('research/asr_v47_primary_batch.json','216aac1'),
                        ('research/asr_v47_source_review_plan.json','d6add0e')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        for p,h in json.loads((ROOT/name).read_text()).get('input_sha256',{}).items():
            assert sha(ROOT/p) == h,p
    docs = json.loads((PUB/'documents.json').read_text())
    lookup = {d['announcement_id']:d for d in docs}
    review = json.loads((PUB/'source_review.json').read_text())
    trans = json.loads((ROOT/'research/asr_v47_term_transcription.json').read_text())
    assert sha(ROOT/'research/asr_v47_term_transcription.json') == review['transcription_sha256']
    texts = {}
    for d in docs:
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        texts[d['announcement_id']] = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert texts[d['announcement_id']] == [p['text'] for p in d['pages']]
    assert len(docs) == 31 and sum(map(len,texts.values())) == 83
    empty = [(ident,i+1) for ident,pages in texts.items() for i,s in enumerate(pages) if not s.strip()]
    assert empty == [('62294348',2)]
    assert review['scanned_page_notes'] == trans['scanned_page_notes']
    assert review['scanned_page_notes'][0]['visually_blank'] is False
    assert review['scanned_page_notes'][0]['used_for_execution_terms'] is False
    non_impl = {'62138833':'PROPOSAL_SOLICITATION','62294348':'INDEPENDENT_DIRECTOR_OPINION',
                '62559642':'FINANCING_PRICE_ADJUSTMENT','62569795':'FINANCING_PRICE_ADJUSTMENT'}
    refs,unknown,numeric_checks = [],0,0
    for d in review['documents']:
        ident = d['announcement_id']
        assert d['visual_review_complete']
        assert d['text_review_complete'] == (ident != '62294348')
        assert d['role'] == non_impl.get(ident,'IMPLEMENTATION')
        first = norm(texts[ident][0])
        if ident == '62512358':
            assert '002528' in first and lookup[ident]['symbol'] == 'sz002524'
        elif ident == '62294348':
            assert '江苏悦达投资股份有限公司' in first and '独立董事' in first
        else:
            assert lookup[ident]['symbol'][2:] in first,(ident,'issuer')
        refs += d['context_evidence']
    old = json.loads((ROOT/'reports_v3/asr_v46/source_review.json').read_text())
    for e,t in zip(review['events'],trans['events']):
        assert (e['index'],e['symbol']) == (t['index'],t['symbol'])
        assert e['primary_dates_verified'] == (e['index'] not in [3,4,5,23])
        ident = e['implementation_source_id']
        text = norm(''.join(texts[ident])) if ident else ''
        numbers = {D(n) for n in re.findall(r'(?<![\d.])\d+(?:\.\d+)?(?![\d.])',text)}
        for group in ['fields','tax_terms']:
            for key,f in e[group].items():
                assert f['value'] == t[group][key]
                if f['value'] is None:
                    assert f == dict(value=None,status='UNKNOWN',evidence=[]);unknown += 1
                else:
                    assert f['evidence'] and f['status'] == 'SOURCE_TRANSCRIBED_CONTEXT_ONLY'
                    refs += f['evidence']
                    if 'date' not in key and D(f['value']) != 0:
                        # Unit check only; exact page citations and recorded visual review supply context.
                        assert D(f['value']) in numbers or D(f['value'])*10 in numbers,(e['index'],key)
                        numeric_checks += 1
        if e['review_reused']:
            prev = next(x for x in old['events'] if x['symbol'] == e['symbol'] and x['ex_date'] == e['ex_date'])
            assert e['fields'] == prev['fields'] and e['tax_terms'] == prev['tax_terms']
        if e['primary_dates_verified']:
            f = e['fields']
            assert e['announcement_date'] <= f['record_date']['value'] < f['ex_date']['value'] == e['ex_date']
            for key in ['record_date','ex_date','cash_pay_date_announced']:
                y,m,d = map(int,f[key]['value'].split('-'))
                assert re.search(fr'{y}年0?{m}月0?{d}日',text),(e['index'],key)
        refs += e['context_evidence']
        assert not any(e[k] for k in ['cash_adapter_ready','mixed_adapter_ready','account_deduction_verified'])
    for r in refs:
        raw = texts[r['announcement_id']][r['page']-1]
        assert raw[r['start']:r['end']] == r['quote'] and r['start'] < r['end']
        d = lookup[r['announcement_id']]
        assert r['source_file'] == d['source_file'] and r['source_sha256'] == d['source_sha256']
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    prior = json.loads((ROOT/'reports_v3/asr_v46/visual_manifest.json').read_text())
    assert sha(PUB/'visual_manifest.json') == review['visual_manifest_sha256']
    assert {(r['announcement_id'],r['page']) for r in visual} == {(k,i+1) for k,ps in texts.items() for i in range(len(ps))}
    assert len(visual) == 83 and sum(r['review_reused'] for r in visual) == 12
    for r in visual:
        assert r['visually_reviewed'] and sha(ROOT/r['file']) == r['sha256']
        assert r['source_sha256'] == lookup[r['announcement_id']]['source_sha256']
        is_empty = (r['announcement_id'],r['page']) in empty
        assert r['text_reviewed'] == (not is_empty)
        assert r['visual_only_scanned_page'] == is_empty
        if r['review_reused']:
            old_row = next(p for p in prior if (p['announcement_id'],p['page']) == (r['announcement_id'],r['page']))
            assert all(r[k] == old_row[k] for k in ['file','sha256','source_sha256'])
            assert not r['new_visual_review'] and old_row['visually_reviewed'] and old_row['text_reviewed']
        else:
            assert r['new_visual_review'] and sha(ROOT/r['contact_file']) == r['contact_sha256']
    assert review['events'][3]['identity_conflict'] and review['events'][4]['date_conflict']
    e = review['events'][5]
    assert e['fields']['record_date']['value'] is None and e['fields']['ex_date']['value'] is None
    assert e['literal_month_day_dates'] == trans['events'][5]['literal_month_day_dates']
    assert '（一）股权登记日：6月6日' in norm(''.join(texts['62549159']))
    assert '123,656,4720123,656,472' in norm(texts['62549159'][3])
    assert '不用资本公积金转增股本' in norm(''.join(texts['62538991']))
    assert '不实施资本公积金转增股本' in norm(''.join(texts['62553776']))
    assert re.search(r'送2股[，,]转增0股', norm(''.join(texts['62558906'])))
    assert all(f['value'] is None for g in ['fields','tax_terms'] for f in review['events'][23][g].values())
    assert review['events'][22]['tax_terms']['announced_initial_net_cash_per_share']['value'] == '0.1325'
    assert not review['new_settlement_candidates'] and not review['new_replay_run']
    result = dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY',primary_documents=31,
        implementation_documents=27,nonimplementation_documents=4,pages_reextracted=83,
        new_visual_pages=71,exact_prior_review_pages=12,scanned_visual_only_pages=1,
        exact_references_verified=len(refs),numeric_unit_presence_checks=numeric_checks,
        numeric_check_limit='Presence/unit checks plus same-agent recorded visual review; not independent semantic approval',
        unknown_fields_preserved=unknown,usable_primary_date_sets=24,excluded_event_indices=[3,4,5,23],
        settlement_candidates=[],new_settlement_adapters=0,
        table_zero_scope='Hengrui transfer0 is contextual transcription only; no executable zero certification or year inference',
        source_review_sha256=sha(PUB/'source_review.json'),visual_manifest_sha256=sha(PUB/'visual_manifest.json'),
        new_replay_run=False,new_pnl_computed=False,qualified_win_rate=None)
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    verify()
