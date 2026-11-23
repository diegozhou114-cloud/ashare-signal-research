"""Independent PDF audit of two complete issuer terms plus v109 derived zeros."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def compact(text):
    return re.sub(r'\s+', '', text)


def date_text(value):
    y, m, d = map(int, value.split('-'))
    return f'{y}年{m}月{d}日'


def check(event, pages, zero, publication):
    assert event['symbol'][2:] in compact(pages[0])[:120]
    assert event['announcement_date'] == publication
    assert (event['symbol'], event['record_date'], event['ex_date'], event['primary_sha256']) == (
        zero['symbol'], zero['record_date'], zero['ex_date'], zero['source_sha256'])
    assert sha(event['source_file']) == event['primary_sha256']
    assert event['derived_zero_component'] == zero
    assert zero['status'] == 'DERIVED_ZERO_FROM_CLOSED_EVENT_CAPITAL_CHANGE_TABLE' and zero['literal_zero'] is False
    assert zero['component'] in ('bonus_per_share', 'transfer_per_share')
    assert event[zero['component']] == zero['value'] == '0'
    counts = zero['published_integer_identity']
    assert counts['after'] - counts['before'] == counts['known_added'] and counts['residual_shares'] == 0
    for binding in event['source_bindings']:
        assert compact(binding['quote']) in compact(pages[binding['page'] - 1])
    # Remove only a standalone leading page number matching the actual PDF page.
    # Raw pages are still compared byte-for-byte with the frozen packet below.
    bodies = [re.sub(r'^\s*' + str(n) + r'\s*\n', '', page, count=1)
              for n, page in enumerate(pages, 1)]
    text = compact(''.join(bodies))
    # Parse tax amounts in their own named contexts, rather than finding numbers anywhere.
    patterns = {
        'announced_net_cash_per_share': r'先按每10股派([0-9.]+)元',
        'announced_short_supplement_per_old_share': r'持股1个月[（(]含1个月[）)]以内[，,]每10股补缴税款([0-9.]+)元',
        'announced_medium_supplement_per_old_share': r'持股1个月以上至1年[（(]含1年[）)]的[，,]每10股补缴税款([0-9.]+)元',
        'cash_per_share': r'每10股(?:送红股[0-9.]+股[，,])?派([0-9.]+)元人民币现金',
    }
    for key, expression in patterns.items():
        matches = re.findall(expression, text)
        assert len(matches) == 1 and D(matches[0]) / 10 == D(event[key]), key
    known = 'bonus_per_share' if zero['component'] == 'transfer_per_share' else 'transfer_per_share'
    expression = r'每10股送红股([0-9.]+)股' if known == 'bonus_per_share' else r'以资本公积金向全体股东每10股转增([0-9.]+)股'
    matches = re.findall(expression, text)
    assert len(matches) == 1 and D(matches[0]) / 10 == D(event[known])
    assert D(event[known]) * counts['before'] == counts['known_added']
    assert '以投资者证券账户为单位计算持股期限' in text and '先进先出' in text
    for key, prefix, suffix in [
        ('record_date', '本次权益分派股权登记日为：', '，除权除息日为：'),
        ('ex_date', '除权除息日为：', '。'),
        ('credit_date', '本次所送（转）股于', '直接记入股东证券账户'),
        ('pay_date', '本公司此次委托中国结算深圳分公司代派的现金红利将于', '通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
        ('first_trading_date', '本次所送（转）的无限售流通股的起始交易日为', '。'),
    ]:
        assert prefix + date_text(event[key]) + suffix in text, key
    assert '若尾数相同时则在尾数相同者中由系统随机排序派发' in text
    a, r, x, p, c, t = [datetime.fromisoformat(event[k]) for k in (
        'announcement_date', 'record_date', 'ex_date', 'pay_date', 'credit_date', 'first_trading_date')]
    assert a <= r < x == p == c == t and r < datetime(2015, 9, 8)
    assert event['investor_scope'] == 'ORDINARY_UNRESTRICTED_INDIVIDUAL'
    assert event['primary_verified'] is True
    assert event['literal_mixed_coefficients'] is True
    assert event['dispatch_flag_meaning'] == 'INTERNAL_LEGACY_CASH_COEFFICIENT_PATH_NOT_LITERAL_ZERO_PROVENANCE'
    for key in ('actual_cash_credit_verified', 'actual_tax_debit_verified',
                'individual_fractional_allocation_verified', 'new_share_tax_age_verified', 'full_PIT_certified'):
        assert event[key] is False, key


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    output = ROOT / spec['output']
    if output.exists():
        raise FileExistsError('Never overwrite a source audit')
    capital = read(spec['capital_audit'])
    assert capital['status'] == 'PASS_5_CLOSED_INTEGER_CAPITAL_COMPONENTS_AND_ALL_23_SOURCE_PAGES'
    zeros = {f['announcement_id']: f for f in capital['component_facts']}
    receipt, packet = read(spec['visual_receipt']), read(spec['source_packet'])
    assert receipt['packet_sha256'] == sha(spec['source_packet'])
    visuals = {(p['announcement_id'], p['page']): p for p in receipt['pages']}
    documents = read('reports_v3/asr_v44/source_review.json')['documents']
    earlier = read('research/asr_v13_reviewed_actions.json')['terms']
    publications = {p['announcement_id']: p['published_date'] for p in documents}
    publications.update({p['source']['announcement_id']: p['source']['published_date'] for p in earlier})
    checked_pages, texts = 0, {}
    for event in spec['events']:
        identifier = event['announcement_id']
        pages = [p.extract_text() or '' for p in PdfReader(ROOT / event['source_file']).pages]
        texts[identifier] = pages
        for n, text in enumerate(pages, 1):
            original = next(p for p in packet if (p['announcement_id'], p['page']) == (identifier, n))
            assert text == original['pypdf_text'] and original['visually_reviewed_this_packet'] is False
            visual = visuals[identifier, n]
            assert visual['visually_reviewed'] is True and visual['source_sha256'] == event['primary_sha256']
            assert sha(visual['visual_file']) == original['visual_sha256'] == visual['visual_sha256']
            checked_pages += 1
        check(event, pages, zeros[identifier], publications[identifier])
    assert len(spec['events']) == 2 and checked_pages == 6
    negatives = []
    base = spec['events'][0]
    for key, value in [('cash_per_share', '2.5'), ('announced_net_cash_per_share', '.225'),
                       ('announced_short_supplement_per_old_share', '.675'),
                       ('announced_medium_supplement_per_old_share', '.225'),
                       ('credit_date', '2013-05-29'), ('first_trading_date', '2013-05-29'),
                       ('announcement_date', '2013-05-20'), ('transfer_per_share', '.1'),
                       ('actual_tax_debit_verified', True), ('new_share_tax_age_verified', True)]:
        changed = deepcopy(base)
        changed[key] = value
        try:
            check(changed, texts[base['announcement_id']], zeros[base['announcement_id']], publications[base['announcement_id']])
        except AssertionError:
            negatives.append(key)
        else:
            raise AssertionError('Negative source control accepted: ' + key)
    output.parent.mkdir(parents=True, exist_ok=False)
    with output.open('x') as out:
        json.dump(dict(status='PASS_V112A_TWO_COMPLETE_ISSUER_TERMS_AND_DERIVED_ZERO_PROVENANCE',
            verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
            auditor_sha256=sha('research/verify_rights_terms_v112a.py'), capital_audit_sha256=sha(spec['capital_audit']),
            source_pdfs=2, source_pages_reparsed=checked_pages, accepted_events=spec['events'],
            negative_controls_passed=negatives, new_http_requests=0, new_account_replays=0,
            actual_broker_reconciled=False, qualified_win_rate=None, model_promoted=False), out,
            ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
    print(output.relative_to(ROOT))


if __name__ == '__main__':
    run(sys.argv[1])
