"""Independent PDF/Decimal audit; does not import the component producer."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def compact(text):
    return re.sub(r'\s+', '', text)


def check(candidate, fact, target, text_pages, visual):
    for key in ('symbol', 'record_date', 'ex_date', 'announcement_id', 'source_file', 'source_sha256'):
        assert candidate[key] == target[key] == fact[key], key
    assert sha(target['source_file']) == target['source_sha256']
    assert target['symbol'][2:] in compact(text_pages[0])[:350]
    complete_text = compact(''.join(text_pages))
    for field in ('record_date', 'ex_date'):
        year, month, day = map(int, target[field].split('-'))
        assert f'{year}年{month}月{day}日' in complete_text, field
    assert candidate['scope'] == 'SAME_EVENT_SAME_SHARE_BASE_CLOSED_CHANGE_TABLE'
    assert candidate['other_changes_excluded_by_reviewed_table'] is True
    complementary = {'bonus_per_share': 'transfer_per_share', 'transfer_per_share': 'bonus_per_share'}
    assert candidate['component'] in complementary
    assert complementary[candidate['component']] == candidate['known_component']
    assert fact['component'] == candidate['component']
    assert {r['role'] for r in candidate['source_bindings']} >= {'scheme', 'header', 'total'}
    for binding in candidate['source_bindings']:
        assert compact(binding['quote']) in compact(text_pages[binding['page'] - 1])
        page = visual[(candidate['announcement_id'], binding['page'])]
        assert page['source_sha256'] == target['source_sha256'] and page['visually_reviewed'] is True
        assert sha(page['visual_file']) == page['visual_sha256']
    row_pages = text_pages[candidate['total_page'] - 1]
    lines = [line for line in row_pages.splitlines() if compact(line).startswith(candidate['row_label'])]
    assert len(lines) == 1, 'Unique published total row required'
    numbers = re.findall(r'\d[\d,]*(?:\.\d+)?', lines[0])
    numbers = [n.replace(',', '') for n in numbers]
    assert numbers == candidate['total_row_numbers'], 'Published column positions/counts changed'
    index = candidate['indices']
    values = {name: Decimal(numbers[i]) for name, i in index.items()}
    assert all(x >= 0 and x == x.to_integral_value() for x in values.values())
    assert values['before'] > 0
    assert values['after'] - values['before'] == values['known_added']
    if 'change_total' in values:
        assert values['change_total'] == values['known_added']
    for name, key in [('before', 'before_shares'), ('after', 'after_shares'), ('known_added', 'known_added_shares')]:
        assert type(candidate[key]) is int and Decimal(candidate[key]) == values[name]
    assert fact['value'] == '0'
    assert fact['status'] == 'DERIVED_ZERO_FROM_CLOSED_EVENT_CAPITAL_CHANGE_TABLE'
    assert fact['literal_zero'] is False
    assert fact['published_integer_identity'] == dict(before=int(values['before']),
        known_added=int(values['known_added']), after=int(values['after']), residual_shares=0)
    assert fact['source_bindings'] == candidate['source_bindings']
    assert fact['use_published_added_count_not_ratio_rounding'] is True
    for field in ('cash_inferred', 'complete_scheme_certified', 'individual_allocation_certified',
                  'share_credit_certified', 'tax_settlement_certified', 'account_settlement_ready'):
        assert fact[field] is False, field


def run(protocol):
    audit = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in audit['frozen_sha256'].items():
        assert sha(path) == digest, path
    spec = read(audit['producer_protocol'])
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    output = ROOT / audit['output']
    if output.exists():
        raise FileExistsError('Never overwrite a component audit')
    targets = {t['announcement_id']: t for t in read(spec['source_protocol'])['targets']}
    packet = read(spec['packet'])
    receipt = read(spec['visual_receipt'])
    assert receipt['packet_sha256'] == sha(spec['packet'])
    assert receipt['new_visual_reviews'] == len(receipt['pages']) == len(packet) == 23
    visuals = {(p['announcement_id'], p['page']): p for p in receipt['pages']}
    assert len(visuals) == 23
    texts = {}
    for identifier, target in targets.items():
        assert sha(target['source_file']) == target['source_sha256']
        texts[identifier] = [p.extract_text() or '' for p in PdfReader(ROOT / target['source_file']).pages]
    for p in packet:
        assert p['pypdf_text'] == texts[p['announcement_id']][p['page'] - 1]
        assert p['visually_reviewed_this_packet'] is False, 'Keep the original preparation receipt unchanged'
        review = visuals[p['announcement_id'], p['page']]
        assert review['visual_sha256'] == p['visual_sha256'] == sha(p['visual_file'])
        assert review['visually_reviewed'] is True
    facts = read(audit['candidates'])
    assert len(spec['candidates']) == len(facts) == 5
    assert [t['announcement_id'] for t in spec['reviewed_events'] if t['closed_identity_candidate']] == [c['announcement_id'] for c in spec['candidates']]
    assert len(spec['reviewed_events']) == len(targets) == 8
    for candidate, fact in zip(spec['candidates'], facts):
        check(candidate, fact, targets[candidate['announcement_id']], texts[candidate['announcement_id']], visuals)
    negative = []
    for change in ('symbol', 'record_date', 'quote', 'count', 'open_scope', 'cash', 'literal_zero'):
        c, f = deepcopy(spec['candidates'][0]), deepcopy(facts[0])
        if change == 'symbol': c['symbol'] = 'sh600000'
        elif change == 'record_date': c['record_date'] = '2013-05-22'
        elif change == 'quote': c['source_bindings'][0]['quote'] = 'This quote does not occur in the original PDF'
        elif change == 'count': c['known_added_shares'] -= 1
        elif change == 'open_scope': c['other_changes_excluded_by_reviewed_table'] = False
        elif change == 'cash': c['component'] = f['component'] = 'cash_per_share'
        elif change == 'literal_zero': f['literal_zero'] = True
        try:
            check(c, f, targets[c['announcement_id']], texts[c['announcement_id']], visuals)
        except AssertionError:
            negative.append(change)
        else:
            raise AssertionError('Negative control accepted: ' + change)
    with output.open('x') as out:
        json.dump(dict(status='PASS_5_CLOSED_INTEGER_CAPITAL_COMPONENTS_AND_ALL_23_SOURCE_PAGES',
            verified_at=datetime.now(timezone.utc).isoformat(), auditor_sha256=sha('research/verify_capital_components_v109.py'),
            audit_protocol_sha256=sha(protocol), producer_protocol_sha256=sha(audit['producer_protocol']),
            component_facts=facts, verified_derived_zero_components=5, source_pdfs_reparsed=8,
            packet_pages_reparsed=23, negative_controls_passed=negative,
            imports_producer_or_account_executor=False, new_http_requests=0, account_replays=0,
            economic_rows_reclassified=0, old_unknown_fields_unchanged=True,
            qualified_win_rate=None, model_promoted=False), out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')
    print(output.relative_to(ROOT))


if __name__ == '__main__':
    run(sys.argv[1])
