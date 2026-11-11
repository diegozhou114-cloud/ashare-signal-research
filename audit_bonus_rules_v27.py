"""Independent raw-source and rational-arithmetic checks; no encoder imports."""
import hashlib
import json
import re
from fractions import Fraction
from pathlib import Path

from bs4 import BeautifulSoup
import pymupdf

ROOT = Path(__file__).resolve().parent
PUB = ROOT / 'reports_v3/asr_v27'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_span(item):
    path = ROOT / item['source_file']
    assert sha(path) == item['source_sha256'], 'Source fingerprint'
    if item['page'] is None:
        text = BeautifulSoup(path.read_bytes(), 'html.parser').get_text(' ', strip=True)
    else:
        with pymupdf.open(path) as doc:
            text = doc[item['page'] - 1].get_text()
    assert 0 <= item['start'] < item['end'] <= len(text), 'Invalid quote offsets'
    assert text[item['start']:item['end']] == item['quote'], 'Quote offsets/content'
    assert text.count(item['quote']) == 1, 'Ambiguous quote'
    return text


def check_coefficients(case):
    inputs, result = case['inputs'], case['result']
    c, b, n, t = [None if inputs[k] is None else Fraction(inputs[k]) for k in
                  ['cash', 'bonus', 'nominal_cny', 'transfer']]
    bonus = Fraction(0) if b == 0 else b * n if b is not None and n is not None else None
    known = c + bonus if c is not None and bonus is not None else None
    trans = Fraction(0) if t is not None and (t == 0 or inputs['transfer_tax'] == 'SHARE_PREMIUM_EXEMPT') else None
    full = known + trans if known is not None and trans is not None else None
    upfront = Fraction(1, 20) if inputs['record_date'] < '2015-09-08' else Fraction(0)
    def equal(key, expected, container=result):
        actual = container[key]
        assert (actual is None if expected is None else actual is not None and Fraction(actual) == expected), key
    equal('bonus_income_cny_per_old_share', bonus)
    equal('cash_bonus_income_cny_per_old_share', known)
    equal('transfer_income_cny_per_old_share', trans)
    equal('full_income_cny_per_old_share', full)
    equal('upfront_rate', upfront)
    equal('cash_bonus_upfront_tax_cny_per_old_share', None if known is None else known * upfront)
    equal('cash_after_cash_bonus_upfront_per_old_share', None if known is None else c - known * upfront)
    equal('full_upfront_tax_cny_per_old_share', None if full is None else full * upfront)
    rates = {'SHORT': Fraction(1, 5), 'MEDIUM': Fraction(1, 10), 'LONG': upfront}
    assert set(result['by_holding_tier']) == set(rates), 'Holding-tier coverage'
    for tier, rate in rates.items():
        values = result['by_holding_tier'][tier]
        equal('total_rate', rate, values)
        equal('cash_bonus_final_tax_cny_per_old_share', None if known is None else known * rate, values)
        equal('cash_bonus_supplement_cny_per_old_share', None if known is None else known * (rate - upfront), values)
        equal('full_final_tax_cny_per_old_share', None if full is None else full * rate, values)
    assert result['interpretation'] == 'CONDITIONAL_COEFFICIENTS_NOT_SETTLEMENT'
    assert result['future_new_share_acquisition_date'] is None
    assert result['investor_scope'] == 'DOMESTIC_INDIVIDUAL_PUBLIC_UNRESTRICTED_A'
    for key in ['event_time_nominal_certified', 'account_allocation_verified',
                'actual_broker_tax_debit_verified', 'books_posted', 'settlement_pass']:
        assert result[key] is False, 'Unjustified certification: ' + key


def verify():
    spec = json.loads((ROOT / 'research/asr_v27_common_rules.json').read_text())
    contract = json.loads((ROOT / 'research/asr_v27_source_contract.json').read_text())
    frozen = dict(spec['frozen_sha256'])
    for name, field in [('research/asr_v26_stage2_review.json', 'frozen_sha256'),
                        ('research/asr_v26_stage2_contract.json', 'files_sha256')]:
        frozen.update(json.loads((ROOT / name).read_text())[field])
    for name, digest in {**frozen, **contract['files_sha256']}.items():
        assert sha(ROOT / name) == digest, 'Changed frozen file: ' + name
    rows = json.loads((PUB / 'requests.json').read_text())
    assert len(rows) <= spec['network']['max_requests']
    for i, row in enumerate(rows):
        assert row['index'] == i
        if i:
            assert rows[i - 1]['finished_at'] <= row['started_at'], 'Requests not serial'
        assert row.get('file') or row.get('error'), 'Missing failed response'
        if row.get('file'):
            assert sha(ROOT / row['file']) == row['sha256']
    reviewed = json.loads((PUB / 'source_review.json').read_text())
    assert [c['index'] for c in reviewed['cases']] == [t['index'] for t in spec['targets']]
    assert reviewed['new_share_tax_age'] == 'UNRESOLVED_NO_APPLICABLE_RULE_CERTIFIED'
    for rule in reviewed['rules'].values():
        check_span(rule['evidence'])
    amendment = check_span(reviewed['rules']['revision_scope']['evidence'])
    assert '第十二条所附税率表一、税率表二，第十三条，第十五条废止' in amendment
    assert '十一、关于派发红股的征税问题' in amendment
    for obs, case in zip(reviewed['nominal_observations'], reviewed['cases']):
        assert obs['index'] == case['index']
        for proof in obs['evidence']:
            check_span(proof)
        assert obs['event_time_nominal_certified'] is False
        nominal = obs['nominal_cny_observed']
        if nominal is None:
            assert not obs['evidence']
        else:
            proof = obs['evidence'][0]
            assert re.search(r'每股面值(?:人民币)?1\s*元', proof['quote'])
            assert obs['published_date'] < case['inputs']['record_date']
        assert case['inputs']['nominal_cny'] == nominal
        original = next(e for e in json.loads((ROOT / case['source_review_file']).read_text())['events'] if e['index'] == case['index'])
        ratios = original.get('field_level_ratios') or {k: original['fields'][k]['value'] for k in
                  ['gross_cash_per_share', 'bonus_per_share', 'transfer_per_share']}
        for inp, field in [('cash', 'gross_cash_per_share'), ('bonus', 'bonus_per_share'), ('transfer', 'transfer_per_share')]:
            assert case['inputs'][inp] == ratios[field], 'Original source ratio altered'
        if case['index'] == 7:
            assert case['inputs']['transfer_tax'] == 'SHARE_PREMIUM_EXEMPT'
            assert '溢价' in ''.join(p['quote'] for p in original['tax_terms']['capital_transfer_tax_evidence'])
        else:
            assert case['inputs']['transfer_tax'] == 'OTHER_OR_UNKNOWN'
        check_coefficients(case)
    for excluded in reviewed['excluded_evidence']:
        if 'evidence' in excluded:
            check_span(excluded['evidence'])
    for page in json.loads((PUB / 'visual_pack.json').read_text()):
        path = ROOT / page['pdf_file']
        with pymupdf.open(path) as pdf:
            p = pdf[page['page'] - 1]
            assert p.get_text() == page['text']
            assert hashlib.sha256(p.get_pixmap(matrix=pymupdf.Matrix(1.3, 1.3), alpha=False).tobytes('png')).hexdigest() == page['image_sha256']
        assert sha(ROOT / page['image_file']) == page['image_sha256']
    hengrui = next(c for c in reviewed['cases'] if c['index'] == 17)
    assert Fraction(hengrui['announced_initial_net_cash']) == Fraction(hengrui['result']['cash_after_cash_bonus_upfront_per_old_share']) == Fraction(85, 1000)
    assert hengrui['result']['full_income_cny_per_old_share'] is None
    summary = json.loads((PUB / 'summary.json').read_text())
    assert summary['source_review_sha256'] == sha(PUB / 'source_review.json')
    assert summary['conditional_nominal_observations'] == 3 and summary['unresolved_nominal_events'] == 2
    assert summary['new_settlement_passes'] == 0 and summary['qualified_win_rate'] is None
    assert summary['settlement_arithmetic_error_cny'] is None
    return dict(passed=True, frozen_files_checked=len(frozen), new_frozen_files_checked=len(contract['files_sha256']),
        events_independently_recomputed=len(reviewed['cases']), full_pages_rerendered=18,
        hengrui_cash_bonus_initial_net_crosscheck='0.085', new_settlement_passes=0,
        settlement_arithmetic_verification_performed=False, settlement_arithmetic_error_cny=None,
        external_third_party_audit=False, qualified_win_rate=None)


if __name__ == '__main__':
    import time
    try:
        result = verify()
    except Exception as exc:
        with (PUB / ('audit_failure_' + str(time.time_ns()) + '.json')).open('x') as handle:
            json.dump(dict(passed=False, error=repr(exc)), handle, ensure_ascii=False, indent=2)
        raise
    with (PUB / 'evidence_audit.json').open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(result)
