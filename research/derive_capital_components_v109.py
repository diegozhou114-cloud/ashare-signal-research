"""Derive only a zero share component from reviewed, closed event tables."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
STATUS = 'DERIVED_ZERO_FROM_CLOSED_EVENT_CAPITAL_CHANGE_TABLE'


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def compact(value):
    return ''.join(value.split())


def derive(candidate):
    if candidate['component'] not in ('bonus_per_share', 'transfer_per_share'):
        raise ValueError('A capital identity cannot infer cash or settlement dates')
    known = 'bonus_per_share' if candidate['component'] == 'transfer_per_share' else 'transfer_per_share'
    if (candidate['known_component'] != known
        or candidate['scope'] != 'SAME_EVENT_SAME_SHARE_BASE_CLOSED_CHANGE_TABLE'
        or candidate['other_changes_excluded_by_reviewed_table'] is not True):
        raise ValueError('Open or mismatched capital-change composition')
    before, after, added = (candidate[k] for k in ('before_shares', 'after_shares', 'known_added_shares'))
    if any(type(v) is not int or v < 0 for v in (before, after, added)) or before == 0:
        raise ValueError('Exact nonnegative published integer share counts required')
    if after - before - added != 0:
        raise ValueError('This release only derives a proven zero residual')
    return dict(symbol=candidate['symbol'], record_date=candidate['record_date'],
        ex_date=candidate['ex_date'], component=candidate['component'], value='0',
        status=STATUS, literal_zero=False, announcement_id=candidate['announcement_id'],
        source_file=candidate['source_file'], source_sha256=candidate['source_sha256'],
        published_integer_identity=dict(before=before, known_added=added, after=after,
                                        residual_shares=0),
        use_published_added_count_not_ratio_rounding=True,
        source_bindings=candidate['source_bindings'], cash_inferred=False,
        complete_scheme_certified=False, individual_allocation_certified=False,
        share_credit_certified=False, tax_settlement_certified=False,
        account_settlement_ready=False)


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, digest in spec['frozen_sha256'].items():
        assert sha(p) == digest, p
    directory = ROOT / spec['report_directory']
    if directory.exists():
        raise FileExistsError('Never overwrite derived component evidence')
    assert len(spec['reviewed_events']) == 8 and len(spec['candidates']) == 5
    packet = read(spec['packet'])
    visual = read(spec['visual_receipt'])
    assert len(packet) == len(visual['pages']) == visual['new_visual_reviews'] == 23
    reviewed = {(r['announcement_id'], r['page']): r for r in visual['pages']}
    source_targets = {r['announcement_id']: r for r in read(spec['source_protocol'])['targets']}
    facts = []
    for candidate in spec['candidates']:
        source = source_targets[candidate['announcement_id']]
        for key in ('symbol', 'record_date', 'ex_date', 'source_file', 'source_sha256'):
            assert candidate[key] == source[key], key
        assert sha(candidate['source_file']) == candidate['source_sha256']
        pages = PdfReader(ROOT / candidate['source_file']).pages
        for binding in candidate['source_bindings']:
            text = pages[binding['page'] - 1].extract_text() or ''
            assert compact(binding['quote']) in compact(text), binding
            review = reviewed[candidate['announcement_id'], binding['page']]
            assert review['visually_reviewed'] and sha(review['visual_file']) == review['visual_sha256']
        facts.append(derive(candidate))
    assert len({(f['symbol'], f['record_date'], f['component']) for f in facts}) == 5
    directory.mkdir(parents=True)
    write(directory / 'component_candidates.json', facts)
    write(directory / 'summary.json', dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol), registration_commit=subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(), reviewed_events=8,
        derived_component_candidates=5, uncertified_candidates_require_independent_audit=True,
        remaining_events_without_closed_capital_identity=3,
        component_candidates_sha256=sha(str((directory / 'component_candidates.json').relative_to(ROOT))),
        new_http_requests=0, new_model_fits=0, account_replays=0, economic_rows_reclassified=0,
        old_unknown_fields_unchanged=True, qualified_win_rate=None, model_promoted=False))
    print(directory.relative_to(ROOT))


if __name__ == '__main__':
    run(sys.argv[1])
