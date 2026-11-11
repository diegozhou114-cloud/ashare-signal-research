"""Validate source evidence and overlay it on the unchanged full research population."""
from collections import Counter
from copy import deepcopy
from decimal import Decimal as D
import csv
import json
import re
import unicodedata

from prepare_source_repair_v33 import ROOT, PUB, REGISTRATION, checked_spec, sha, write_new
from asr_evidence_gaps_v32 import RATIOS, CLOCKS, TAX_BANDS, load_inputs, build


def canonical(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def validate_quotes(value, documents):
    """Check every raw source span, including tax, rounding and excluded roles."""
    if isinstance(value, dict):
        if {'announcement_id','page','start','end','quote'} <= value.keys():
            d = documents[value['announcement_id']]
            assert d['source_available']
            assert (value['source_file'], value['source_sha256']) == (d['source_file'], d['source_sha256'])
            text = d['pages'][value['page']-1]['text']
            assert 0 <= value['start'] < value['end'] <= len(text)
            assert text[value['start']:value['end']] == value['quote']
            return 1
        return sum(validate_quotes(v, documents) for k,v in value.items() if k not in ['documents','reading_sheets'])
    if isinstance(value, list):
        return sum(validate_quotes(v, documents) for v in value)
    return 0


def quoted(value):
    return ''.join(canonical(q['quote']) for q in value['evidence'])


def verify_event(e, original, prior):
    assert all(e[k] == original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    assert e['implementation_source_id'] == e['source_id']
    i = e['index']; docs = {d['announcement_id']:d for d in original['documents']}
    count = validate_quotes(e, docs)
    ratios = prior.get('field_level_ratios') or {k:prior['fields'][k]['value'] for k in RATIOS}
    assert {k:e['fields'][k]['value'] for k in RATIOS} == ratios
    for name in RATIOS:
        f = e['fields'][name]
        if 'fields' in prior:
            assert f == prior['fields'][name]
        assert f['status'] == ('UNKNOWN' if f['value'] is None else 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY')
        if f['value'] is None:
            assert not f['evidence']; continue
        assert f['evidence'] and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL' and f['share_class'] == 'A'
        if f['method'] != 'EXPLICIT_NEGATIVE':
            assert D(f['value']) == D(f['literal_amount'])/f['unit_shares']
            assert f['literal_amount'] in quoted(f)
            if 'fields' not in prior:
                text = quoted(f)
                if name == RATIOS[0]:
                    assert '含税' in text
                    m = re.search(r'每(10|1)?股(?:派发现金(?:红利|股利)?(?:人民币)?|派|现金红利)(\d+(?:\.\d+)?)', text)
                else:
                    m = re.search(r'每(10|1)?股(?:派送红股|转增)(\d+(?:\.\d+)?)股', text)
                assert m and (int(m[1] or '1'),m[2]) == (f['unit_shares'],f['literal_amount'])
        elif 'fields' not in prior:
            text = quoted(f)
            negative = (r'不送(?:红股|股)|送红股0股|不进行资本公积金转增股本和送股' if name == RATIOS[1]
                        else r'不(?:以|进行)?(?:资本)?公积金?转增股本|不转增')
            assert re.search(negative,text)
    no_shares = all(ratios[k] == '0' for k in RATIOS[1:])
    for name in CLOCKS:
        f = e['fields'][name]
        if 'fields' in prior:
            assert f == prior['fields'][name]; continue
        if f['status'] == 'UNKNOWN':
            assert f['value'] is None and not f['evidence']
            assert i == 212 and name == CLOCKS[2]
            continue
        if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
            assert no_shares and name != CLOCKS[0] and f['value'] is None and f['evidence']
            continue
        assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class'] == 'A'
        assert f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
        # Preserve whitespace boundaries between neighbouring date cells.
        raw = ''.join(q['quote'] for q in f['evidence'])
        found = re.findall(r'(\d{4})\s*[年/]\s*(\d{1,2})\s*[月/]\s*(\d{1,2})', raw)
        dates = ['%04d-%02d-%02d' % tuple(map(int,v)) for v in found]
        assert dates and dates[-1] == f['value']
        text = quoted(f)
        if name == CLOCKS[0]:
            assert ('现金红利发放日' in text and 'A股' in text) or ('现金红利将于' in text and '直接划入其资金账户' in text)
            assert 'B股' not in text
        else:
            assert ('直接记入股东证券账户' if name == CLOCKS[1] else '起始交易日') in text
    t = e['tax_terms']
    assert t['account_tax_deduction_verified'] is False
    assert t['investor_scope'] == 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    if 'fields' in prior:
        assert t == prior['tax_terms']
    else:
        text = quoted(t)
        assert t['initial_withholding_rate'] == '0'
        assert '无限售' in text and ('暂不扣缴个人所得税' in text or i == 114 and '先按每10股派4.084341元' in text)
        assert t['initial_withholding_basis'] == ('EXPLICIT_GROSS_EQUALS_INITIAL_NET' if i == 114 else 'EXPLICIT_TEMPORARY_NO_WITHHOLDING')
        net = t['initial_net_cash_announced_units']
        if net:
            assert i in [69,114]
            assert D(t['initial_net_cash_per_share_announced']) == D(net['literal_amount'])/net['unit_shares'] == D(ratios[RATIOS[0]])
            assert net['literal_amount'] in text and t['initial_net_cash_evidence']
        else:
            assert i not in [69,114] and t['initial_net_cash_per_share_announced'] is None
        if i != 69:
            amounts = re.findall(r'每10股补缴税款(\d+(?:\.\d+)?)元', text)
            assert len(amounts) == 2 and '持股超过1年的,不需补缴税款' in text
            units = t['supplement_announced_units']
            assert units['unit_shares'] == 10 and list(units['literal_amounts'].values()) == [*amounts,None]
            assert [D(t['supplement_per_share_announced'][b]) for b in TAX_BANDS] == [*(D(v)/10 for v in amounts),D(0)]
        if i == 69:
            assert '实际税负为20%' in text and '实际税负为10%' in text and '暂免征收个人所得税' in text
            assert t['final_rates'] == dict(zip(TAX_BANDS,['0.2','0.1','0']))
            assert t['final_rates_basis'] == 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
        elif i == 113:
            assert [D(t['final_rates'][b]) for b in TAX_BANDS] == [D(t['supplement_per_share_announced'][b])/D(ratios[RATIOS[0]]) for b in TAX_BANDS]
            assert t['final_rates_basis'] == 'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_EXACT_ANNOUNCED_SUPPLEMENT'
        else:
            assert t['final_rates'] is None and t['final_rates_basis'].startswith('UNKNOWN_')
        assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['bonus_tax_basis_per_share'] is None
    all_read = all(d['source_available'] for d in docs.values())
    assert e['all_associated_documents_reviewed'] is all_read
    assert e['unavailable_source_ids'] == [d['announcement_id'] for d in docs.values() if not d['source_available']]
    if i == 134:
        assert e['unresolved_gross_amount_conflict'] is True
        assert len(e['source_conflicts']) == 1 and e['source_conflicts'][0]['resolved'] is False
        c = e['source_conflicts'][0]
        assert c['literal_values'] == ['0.559889','0.55988'] and c['unit_shares'] == 10
        assert c['associated_repetitions_are_not_corrections'] is True
        assert {q['announcement_id'] for q in c['evidence']} == set(docs)
        assert all(v in quoted(c) for v in c['literal_values'])
    if i == 202:
        c = e['source_conflicts'][-1]
        assert c['kind'] == 'SUPPLEMENT_PRINTED_YEAR_CONFLICT_NOT_PIT_CLOCK' and c['resolved'] is False
        assert c['values'] == ['2016','2015'] and all(v in quoted(c) for v in c['values'])
    if i in [207,212]:
        assert e['allocation_rounding_evidence']
        s = quoted(dict(evidence=e['allocation_rounding_evidence']))
        assert all(v in s for v in ['不足1股','尾数由大到小','由系统随机排序派发','直至实际'])
        if i == 207: assert all(v in s for v in ['循环进位','零碎股转现金','应另行说明'])
    for r in e.get('excluded_roles',[]):
        assert not any(word in r['role'] for word in ['CURRENT_IMPLEMENTATION_ACTUAL','ACCOUNT_EXECUTION_PRICE','ACCOUNT_ALLOCATION_ROUNDING'])
        assert r['evidence']
    complete = no_shares and all(ratios[k] is not None for k in RATIOS) and t['initial_withholding_rate'] is not None and t['final_rates'] is not None and all_read
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
        assert e[k] is False
    assert e['visual_reviewed'] is True
    return count


def prepare_overlay(review=None):
    registration = checked_spec()
    spec, inputs = load_inputs()
    pack = json.loads((PUB/'visual_pack.json').read_text())
    review = json.loads((PUB/'source_review.json').read_text()) if review is None else review
    assert review['registration_commit'] == REGISTRATION
    assert review['visual_pack_sha256'] == sha(PUB/'visual_pack.json')
    assert review['reading_sheets_sha256'] == sha(PUB/'reading_sheets.json')
    assert [e['index'] for e in review['events']] == registration['event_indices'] == [e['index'] for e in pack]
    sheets = json.loads((PUB/'reading_sheets.json').read_text())
    quotes = 0; progress = deepcopy(inputs[spec['paths']['progress']])
    for e, original, target in zip(review['events'], pack, registration['events'], strict=True):
        prior = next(p for p in inputs[target['source_review']]['events'] if p['index'] == e['index'])
        assert e['prior_source_review'] == target['source_review'] and e['prior_source_review_sha256'] == sha(ROOT/target['source_review'])
        assert e['reading_sheets'] == [s for s in sheets if s['index'] == e['index']]
        quotes += verify_event(e, original, prior)
        row = progress[e['index']]
        row['source_review'] = 'reports_v3/asr_v33/source_review.json'
        row['review_state'] = 'ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS'
    spec = deepcopy(spec)
    spec['phase'] = registration['phase']
    spec['expected'].update(issuer_complete_events=47, partial_events=169)
    spec['paths']['progress'] = 'reports_v3/asr_v33/term_review_progress.json'
    inputs = dict(inputs, **{'reports_v3/asr_v33/source_review.json':review, spec['paths']['progress']:progress})
    result = build(spec, inputs)
    before = json.loads((ROOT/'reports_v3/asr_v32/event_gaps.json').read_text())
    deltas = []
    for old, new in zip(before, result[0], strict=True):
        if old != new:
            assert new['index'] in registration['event_indices']
            deltas.append(dict(index=new['index'], removed_gap_codes=sorted(set(old['public_evidence_gap_codes'])-set(new['public_evidence_gap_codes'])),
                added_gap_codes=sorted(set(new['public_evidence_gap_codes'])-set(old['public_evidence_gap_codes'])),
                new_value_dates=sum(old['dates'][k]['value'] is None and new['dates'][k]['value'] is not None for k in CLOCKS),
                new_not_applicable_dates=sum(old['dates'][k]['status'] != new['dates'][k]['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for k in CLOCKS)))
    summary = result[3]
    summary.update(registration_commit=REGISTRATION, input_sha256=registration['input_sha256'],
        repair_events=11, repair_associations=sum(e['associations'] for e in result[0] if e['index'] in registration['event_indices']),
        associated_document_records=15, readable_pdfs_reviewed=14, readable_pages_reviewed=47, reading_sheets_reviewed=16,
        unavailable_document_records=1, new_ratio_fields_verified=0, new_source_fields_verified=10,
        new_announced_date_values=10, new_explicit_not_applicable_date_classifications=10,
        new_initial_tax_rate_records=7, new_final_tax_band_sets=2, new_issuer_complete_events=2,
        source_quote_spans_checked=quotes, source_overlay_only=True, registered_http_budget=0)
    # v32's field says zero because it is an inventory; here ten newly certified dates are explicit.
    summary.pop('inputs_sha256')
    return progress, result, deltas


def publish():
    progress, (events, associations, queue, summary), deltas = prepare_overlay()
    for name, obj in [('term_review_progress.json',progress), ('event_gaps.json',events), ('repair_queue.json',queue),
                      ('summary.json',summary), ('gap_changes.json',deltas)]:
        write_new(PUB/name,obj)
    with (PUB/'association_gaps.csv').open('x', newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(associations[0]),lineterminator='\n')
        writer.writeheader()
        for row in associations:
            writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,list) else v for k,v in row.items()})
    print({k:summary[k] for k in ['review_states','new_announced_date_values','legacy_review_indices','all_document_review_attestations']})


if __name__ == '__main__':
    publish()
