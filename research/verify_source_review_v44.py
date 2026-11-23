"""Re-extract sources, audit scope/quotes, and check executable literal terms.

The verifier checks provenance and arithmetic, not a second visual review or
broker receipts. Primary context-only fields are not all executable terms.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from decimal import Decimal as D

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v44'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify():
    for name, commit in [('research/asr_v44_primary_batch.json', '8b64903'),
                         ('research/asr_v44_source_review_plan.json', 'db8816a'),
                         ('research/asr_v44_settlement_supplement.json', 'db8816a')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
        for p, h in json.loads((ROOT/name).read_text())['input_sha256'].items():
            assert sha(ROOT/p) == h, p
    docs = json.loads((PUB/'documents.json').read_text())
    supp_docs = json.loads((PUB/'supplement/documents.json').read_text())
    review = json.loads((PUB/'source_review.json').read_text())
    supp = json.loads((PUB/'supplement/source_review.json').read_text())
    transcription = json.loads((ROOT/'research/asr_v44_term_transcription.json').read_text())
    assert sha(ROOT/'research/asr_v44_term_transcription.json') == review['transcription_sha256']
    sources, texts, extracted = {}, {}, 0
    for d in docs+supp_docs:
        ident = d['announcement_id']
        assert sha(ROOT/d['source_file']) == d['source_sha256']
        raw = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
        assert raw == [p['text'] for p in d['pages']], ident
        texts[ident], sources[ident] = raw, d
        extracted += len(raw)
    assert len(docs) == 29 and len(supp_docs) == 8 and extracted == 724
    requests = json.loads((PUB/'supplement/requests.json').read_text())
    registered = json.loads((ROOT/'research/asr_v44_settlement_supplement.json').read_text())['documents']
    assert len(requests) == len(registered) == 8
    for req, d, target in zip(requests, supp_docs, registered):
        assert req['state'] == 'RESPONSE' and req['status_code'] == 200
        assert req['key'] == ['GET', target['url'], None]
        assert req['file'] == d['source_file'] and req['sha256'] == d['source_sha256']
        assert req['bytes'] == (ROOT/req['file']).stat().st_size
        assert d['announcement_id'] == target['announcement_id']

    refs = []
    for d in review['documents']:
        ident = d['announcement_id']
        assert d['all_pages_text_and_visual_reviewed']
        header = ''.join(texts[ident][0].split())
        if ident == '62512358':
            assert '002528' in header and '光正钢结构股份有限公司' in header
            assert sources[ident]['symbol'] == 'sz002524'
        else:
            assert sources[ident]['symbol'][2:] in header
        assert d['used_for_execution_dates'] == (ident not in ['62278185', '62512358', '62512459'])
        refs += d['context_evidence']
    unknown = 0
    for e, t in zip(review['events'], transcription['events']):
        assert e['index'] == t['index']
        for group in ['fields', 'tax_terms']:
            for key, f in e[group].items():
                assert f['value'] == t[group][key]
                if f['value'] is None:
                    assert f == dict(value=None, status='UNKNOWN', evidence=[])
                    unknown += 1
                else:
                    assert f['evidence'] and f['status'] == 'SOURCE_TRANSCRIBED_CONTEXT_ONLY'
                    refs += f['evidence']
        assert e['primary_dates_verified'] == (e['index'] not in [26, 27])
        if e['primary_dates_verified']:
            f = e['fields']
            assert e['announcement_date'] <= f['record_date']['value'] < f['ex_date']['value'] == e['ex_date']
            normalized = ''.join(''.join(texts[e['implementation_source_id']]).split())
            for key in ['record_date', 'ex_date', 'cash_pay_date_announced']:
                date = f[key]['value']
                y, m, d = map(int, date.split('-'))
                if e['index'] == 7:
                    assert f'{m}月{d}日' in normalized and '2013年5月17日' in normalized
                else:
                    assert re.search(fr'{y}年0?{m}月0?{d}日', normalized), (e['index'], key)
        refs += e['context_evidence']
    for e in supp['events']:
        for values in e['evidence'].values():
            refs += values
    for r in refs:
        raw = texts[r['announcement_id']][r['page']-1]
        assert raw[r['start']:r['end']] == r['quote'] and r['start'] < r['end']
        assert sha(ROOT/r['source_file']) == r['source_sha256']
    visual = json.loads((PUB/'visual_manifest.json').read_text())
    assert len(visual) == 112 and sha(PUB/'visual_manifest.json') == review['visual_manifest_sha256']
    expected = {(d['announcement_id'], p['page']) for d in docs for p in d['pages']}
    expected |= {(k, p) for k, pages in transcription['supplementary_reviewed_pages'].items() for p in pages}
    assert {(r['announcement_id'], r['page']) for r in visual} == expected
    for r in visual:
        assert r['text_reviewed'] and r['visually_reviewed']
        assert sha(ROOT/r['file']) == r['sha256']
        assert r['source_sha256'] == sources[r['announcement_id']]['source_sha256']
    assert supp['targeted_pages_reviewed'] == 26 and not supp['annual_reports_fully_visually_reviewed']
    for d in supp['documents']:
        assert d['reviewed_pdf_pages'] == transcription['supplementary_reviewed_pages'][d['announcement_id']]
        assert d['all_pages_text_and_visual_reviewed'] == (len(d['reviewed_pdf_pages']) == len(texts[d['announcement_id']]))

    # Independent literal witnesses for every proposed new settlement event.
    witnesses = {
        0: [('每10股派送现金3元', '0.30', 10), ('每股派发现金红利0.285元', '0.285', 1),
            ('每股补缴税款0.045元', '0.045', 1), ('每股补缴税款0.015元', '0.015', 1)],
        1: [('每10股派5.80元人民币现金', '0.58', 10), ('先按每10股派5.51元', '0.551', 10),
            ('每10股补缴税款0.87元', '0.087', 10), ('每10股补缴税款0.29元', '0.029', 10), ('每10股转增5股', '0.5', 10)],
        2: [('每10股派0.5元人民币现金', '0.05', 10), ('先按每10股派0.475元', '0.0475', 10),
            ('每10股补缴税款0.075元', '0.0075', 10), ('每10股补缴税款0.025元', '0.0025', 10)],
        3: [('每10股派0.500元人民币现金', '0.05', 10), ('先按每10股派0.475元', '0.0475', 10),
            ('每10股补缴税款0.075元', '0.0075', 10), ('每10股补缴税款0.025元', '0.0025', 10), ('每10股转增2股', '0.2', 10)],
        17: [('每10股送红股2.0股', '0.2', 10), ('派0.50元人民币现金', '0.05', 10),
             ('先按每10股派0.375元', '0.0375', 10), ('每10股补缴税款0.375元', '0.0375', 10),
             ('每10股补缴税款0.125元', '0.0125', 10), ('每10股转增5.0股', '0.5', 10)],
        19: [('每股派发现金红利0.11元', '0.11', 1), ('每股派发现金红利0.1045元', '0.1045', 1)]}
    certified = []
    approved = {e['index']: e for e in supp['events']}
    for index, clauses in witnesses.items():
        e = review['events'][index]
        normalized = ''.join(''.join(texts[e['implementation_source_id']]).split())
        for quote, value, unit in clauses:
            assert quote in normalized, (index, quote)
            literal = re.findall(r'\d+(?:\.\d+)?', quote)[-1]
            assert D(literal)/unit == D(value)
        if index in approved:
            a = approved[index]
            annual = ''.join(texts[a['annual_source_id']][a['table_pdf_page']-1].split())
            agm = ''.join(''.join(texts[a['adoption_source_id']]).split())
            assert '2012' in agm and '利润分配' in agm and '年度报告' in agm
            assert any(q in agm for q in ['无增加、变更、否决提案', '没有增加、否决或变更议案',
                                          '没有增加、否决、或变更议案', '不存在否决或修改提案'])
            if index == 0:
                assert '不送股不转增' in agm and '每10股派送现金3元' in agm
            else:
                assert '每10股送红股数（股）0' in annual
                expected_transfer = {1:'5', 2:'0', 3:'2'}[index]
                assert '每10股转增数（股）'+expected_transfer in annual
        if index == 19:
            assert '本次不进行送股和资本公积金转增股本' in normalized
            assert '先按5％税率代扣个人所得税' in normalized
            assert all('实际税负为'+rate+'%' in normalized for rate in ['20','10','5'])
        certified.append(dict(index=index, symbol=e['symbol'], ex_date=e['ex_date'],
            route='CASH_PLUS_TRANSFER_ZERO_BONUS' if index in [1,3] else 'LITERAL_MIXED' if index == 17 else 'PURE_CASH',
            literal_witnesses=[dict(quote=q, per_old_share=v, unit_shares=u) for q,v,u in clauses],
            source_review_sha256=sha(PUB/'source_review.json'), actual_broker_verified=False))
    # Conflicts are literal retained evidence; neither may enable date overlay.
    sy = review['events'][27]
    assert sy['date_conflict'] and sy['fields']['ex_date']['value'] == '2012-05-29'
    assert sy['fields']['record_date']['value'] == '2013-05-28'
    assert sy['tax_terms']['announced_initial_net_cash_per_share']['value'] == '0.09'
    assert review['events'][26]['identity_conflict']
    assert review['events'][25]['fields']['gross_cash_per_share']['value'] == '0.1798148'
    assert review['events'][14]['tax_terms']['announced_initial_net_cash_per_share']['value'] == '0.64'
    result = dict(status='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY', primary_documents=29, primary_pages=86,
        supplementary_documents=8, supplementary_pages_reextracted=638, supplementary_pages_visually_reviewed=26,
        all_exact_references=len(refs), reviewed_page_hashes=112, unknown_fields_preserved=unknown,
        usable_primary_date_sets=26, excluded_conflicted_event_indices=[26,27], settlement_candidates=certified,
        visual_scope='Initial visual review recorded; hash verification is not a second visual review',
        source_review_sha256=sha(PUB/'source_review.json'), supplement_review_sha256=sha(PUB/'supplement/source_review.json'),
        qualified_win_rate=None, new_replay_run=False)
    with (PUB/'source_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print('PASS:37 PDFs re-extracted,112 reviewed-page hashes,26 usable date sets,6 bounded settlement candidates')


if __name__ == '__main__':
    verify()
