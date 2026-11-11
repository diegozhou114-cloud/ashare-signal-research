"""Encode manually read v27 sources, retaining their applicability limits."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup
import pymupdf

from bonus_tax_v27 import dividend_components

ROOT = Path(__file__).resolve().parent
PUB = ROOT / 'reports_v3/asr_v27'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evidence(row, quote, page=None):
    path = ROOT / row['file']
    if sha(path) != row['sha256']:
        raise ValueError('Changed source')
    text = (pymupdf.open(path)[page - 1].get_text() if page else
            BeautifulSoup(path.read_bytes(), 'html.parser').get_text(' ', strip=True))
    if text.count(quote) != 1:
        raise ValueError('Quote must identify one exact source span')
    start = text.index(quote)
    return dict(source_file=row['file'], source_sha256=row['sha256'],
                page=page, start=start, end=start + len(quote), quote=quote)


def write_new(name, value):
    with (PUB / name).open('x') as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def run():
    spec = json.loads((ROOT / 'research/asr_v27_common_rules.json').read_text())
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Frozen input changed: ' + name)
    requests = json.loads((PUB / 'requests.json').read_text())
    assert len(requests) <= spec['network']['max_requests']
    visual = json.loads((PUB / 'visual_pack.json').read_text())
    review = dict(reviewed_at=datetime.now(timezone.utc).isoformat(),
        phase=spec['phase'], registration_commit='1d77ab2', rules={},
        relevant_complete_pages_reviewed=len(visual), entire_annual_reports_visually_reviewed=False,
        network_requests=len(requests), nominal_observations=[], cases=[],
        new_share_tax_age='UNRESOLVED_NO_APPLICABLE_RULE_CERTIFIED',
        status='PAPER_ONLY_BLOCKED', qualified_win_rate=None, books_posted=False)
    definitions = {
        'bonus_face_income': (46, '1994-01-01',
            '股份制企业在分配股息、红利时，以股票形式向股东个人支付应得的股息、红利（即派发红股），应以派发红股的股票票面金额为收入额，按利息、股息、红利项目计征个人所得税。'),
        'revision_scope': (46, '2016-05-29',
            '自2016年5月29日，第十二条所附税率表一、税率表二，第十三条，第十五条废止。'),
        'bonus_not_capital_transfer': (44, '1997-12-25',
            '二、股份制企业用盈余公积金派发红股属于股息、红利性质的分配，对个人取得的红股数额，应作为个人所得征税。'),
        'premium_exemption_scope': (28, '1998-05-15',
            '中所表述的“资本公积金”是指股份制企业股票溢价发行收入所形成的资本公积金。将此转增股本由个人取得的数额，不作为应税所得征收个人所得税。而与此不相符合的其他资本公积金分配个人所得部分，应当依法征收个人所得税。')}
    for name, (index, effective, quote) in definitions.items():
        review['rules'][name] = dict(evidence=evidence(requests[index], quote),
            effective_or_referenced_date=effective, source_url=requests[index]['response_url'],
            use='Income definition only; differentiated rates follow frozen v20 official rules')
    # Two charters explicitly defer effectiveness to shareholder approval. Their
    # par statements support conditional coefficients, not event-time certification.
    nominal = {17: (22, 4, '每股面值1 元。', '2015-04-02'),
               18: (42, 4, '每股面值1 元。', '2017-03-11'),
               212: (40, 111, '每股面值人民币1 元。', '2023-03-17')}
    observation_limits = {
        6: '2021 charter mentions1.00 only in2010 historical distribution; current article and2021 annual report do not certify2022 event nominal. No inference from capital/shares.',
        7: '2018 charter states RMB denomination without amount;2017 annual report keyword scan supplied no applicable explicit nominal. Not proof none exists.',
        17: 'Pre-event charter statement; shareholder-approval effectiveness not certified for the event. Conditional input only.',
        18: 'Pre-event charter statement; shareholder-approval effectiveness not certified for the event. Conditional input only.',
        212: 'Annual-report current nominal statement published2023-03-17, board approved2023-03-16; event-time continuity not certified. Cover incorrectly prints2022-03-17; retained.'}
    candidates = json.loads((ROOT / 'reports_v3/asr_v25/event_candidates.json').read_text())
    for target in spec['targets']:
        index = target['index']
        old = next(e for e in json.loads((ROOT / target['source_review_file']).read_text())['events'] if e['index'] == index)
        ratios = old.get('field_level_ratios') or {k: old['fields'][k]['value'] for k in
                    ['gross_cash_per_share', 'bonus_per_share', 'transfer_per_share']}
        observed = None
        proofs = []
        if index in nominal:
            rid, page, quote, published = nominal[index]
            observed = '1'
            proofs.append(evidence(requests[rid], quote, page))
            if index in (17, 18):
                proofs.append(evidence(requests[rid], '本章程自股东大会通过之日起施行。原章程废止。', 37))
        else:
            published = None
        review['nominal_observations'].append(dict(index=index, nominal_cny_observed=observed,
            published_date=published, event_time_nominal_certified=False,
            limitation=observation_limits[index], evidence=proofs))
        # All five events stay in output, including both unresolved nominal values.
        inputs = dict(cash=ratios['gross_cash_per_share'], bonus=ratios['bonus_per_share'],
            nominal_cny=observed, transfer=ratios['transfer_per_share'],
            transfer_tax='SHARE_PREMIUM_EXEMPT' if index == 7 else 'OTHER_OR_UNKNOWN',
            record_date=candidates[index]['record_date'])
        result = dividend_components(**inputs)
        review['cases'].append(dict(target, inputs=inputs, result=result,
            source_review_sha256=sha(ROOT / target['source_review_file']),
            status='CONDITIONAL_SOURCE_DERIVATION' if observed else 'NOMINAL_UNRESOLVED',
            announced_initial_net_cash=old.get('tax_terms', {}).get('initial_net_cash_per_share_announced'),
            comparison_scope='Known cash-plus-bonus component only; unknown transfer tax remains unknown'))
    review['excluded_evidence'] = [
        dict(request_index=20, page=4, reason='Face1.00 statement applies to2010 history, not certified for2022 event',
             evidence=evidence(requests[20], '（每股面值1.00 元），并于2010 年5 月19 日实施。', 4)),
        dict(request_index=36, page=1, reason='Valuer reply was mistakenly selected from annual-report query; not an annual report or nominal proof. Correct annual report retained as request43.'),
        dict(request_index=40, page=1, reason='Cover prints2022-03-17; directory says2023-03-17, page111 board approval2023-03-16. Do not rewrite or use cover as publication clock.')]
    review['raw_text_scan_only'] = [dict(request_index=i, pages=len(pymupdf.open(ROOT / requests[i]['file']))) for i in (38, 43)]
    write_new('source_review.json', review)
    summary = dict(name='asr', phase=spec['phase'], status='PAPER_ONLY_BLOCKED',
        target_events=len(spec['targets']), conditional_nominal_observations=sum(c['inputs']['nominal_cny'] is not None for c in review['cases']),
        unresolved_nominal_events=sum(c['inputs']['nominal_cny'] is None for c in review['cases']),
        conditional_bonus_income_per_old_share={str(c['index']): c['result']['bonus_income_cny_per_old_share'] for c in review['cases']},
        source_review_sha256=sha(PUB / 'source_review.json'), network_requests=len(requests),
        relevant_complete_pages_reviewed=len(visual), old_event_review_progress_unchanged=True,
        new_issuer_terms_complete=0, new_settlement_passes=0, new_pnl_computed=False,
        qualified_win_rate=None, model_retrained=False, new_market_backtest=False,
        settlement_arithmetic_verification_performed=False, settlement_arithmetic_error_cny=None,
        original_overdue_batches_closed=0, complete_event_coverage=False, strict_pit_complete=False,
        live_trading_approved=False, external_review='NOT_USED_USER_REQUEST')
    write_new('summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
