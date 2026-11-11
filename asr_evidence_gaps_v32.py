"""Inventory frozen evidence gaps without promoting candidates or replaying trades."""
from collections import Counter, defaultdict
import csv
from datetime import date
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v32_gap_inventory.json'
REGISTRATION = '7db2120'
RATIOS = ('gross_cash_per_share', 'bonus_per_share', 'transfer_per_share')
CLOCKS = ('cash_pay_date_announced', 'share_credit_date_announced', 'first_trading_date_announced')
TAX_BANDS = ('one_month_inclusive', 'over_one_month_through_one_year_inclusive', 'over_one_year')
KEY = ('account', 'batch_id', 'symbol', 'ex_date')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def number(value):
    check(isinstance(value, str), 'Reviewed financial values must remain decimal strings')
    result = Decimal(value)
    check(result.is_finite() and result >= 0, 'Invalid reviewed financial value')
    return result


def flag(value):
    """CSV False is false; an absent value is unknown, never true."""
    if value is None or type(value) is bool:
        return value
    check(value in ('True', 'False'), 'Invalid evidence flag')
    return value == 'True'


def identity(row):
    return tuple(str(row[k]) for k in KEY)


def event_gaps(progress, candidate, review, catalog):
    for k in ('index', 'symbol', 'ex_date'):
        check(progress[k] == candidate[k] == review[k], 'Event identity mismatch')
    legacy = 'fields' not in review
    reviewed = review['field_level_ratios'] if legacy else {k: review['fields'][k]['value'] for k in RATIOS}
    ratios = progress['source_verified_ratios']
    check(set(ratios) == set(RATIOS) and ratios == reviewed, 'Progress/review ratio mismatch')
    if not legacy:
        for k in RATIOS:
            check(review['fields'][k]['status'] == ('UNKNOWN' if ratios[k] is None else 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY'),
                  'Ratio is not a reviewed source value')
    for value in ratios.values():
        if value is not None:
            number(value)
    gaps = ['LEGACY_REVIEW_FIELDS_NOT_RECORDED'] if legacy else []
    gaps += ['RATIO_UNKNOWN:' + k for k in RATIOS if ratios[k] is None]
    no_shares = all(ratios[k] is not None and number(ratios[k]) == 0 for k in RATIOS[1:])
    dates = {}
    for k in CLOCKS:
        field = dict(value=None, status='NOT_RECORDED_LEGACY_REVIEW') if legacy else review['fields'][k]
        value, status = field['value'], field['status']
        if status == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY':
            check(isinstance(value, str) and date.fromisoformat(value).isoformat() == value, 'Invalid date')
        elif status == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
            check(k != CLOCKS[0] and no_shares and value is None, 'Unsupported not-applicable date')
        else:
            check(status in ('UNKNOWN', 'NOT_RECORDED_LEGACY_REVIEW') and value is None, 'Unknown date status')
            gaps.append('DATE_NOT_RECORDED:' + k if legacy else 'DATE_UNKNOWN:' + k)
        dates[k] = dict(value=value, status=status)

    tax = review.get('tax_terms', {})
    initial = tax.get('initial_withholding_rate')
    rates = tax.get('final_rates')
    if initial is None:
        gaps.append('INITIAL_TAX_RATE_NOT_RECORDED' if legacy else 'INITIAL_TAX_RATE_UNKNOWN')
    else:
        check(number(initial) <= 1, 'Invalid initial tax rate')
    if rates is None:
        gaps.append('FINAL_TAX_RATES_NOT_RECORDED' if legacy else 'FINAL_TAX_RATES_UNKNOWN')
    else:
        check(set(rates) == set(TAX_BANDS), 'Incomplete final tax bands')
        check(all(number(v) <= 1 for v in rates.values()), 'Invalid final tax rate')
    for kind, field in [('BONUS', 'bonus_per_share'), ('TRANSFER', 'transfer_per_share')]:
        if ratios[field] is not None and number(ratios[field]) > 0:
            if kind == 'BONUS' and tax.get('bonus_tax_basis_per_share') is None:
                gaps.append('POSITIVE_BONUS_TAX_BASIS_UNKNOWN')
            if kind == 'TRANSFER' and tax.get('capital_transfer_tax_status', 'UNKNOWN') == 'UNKNOWN':
                gaps.append('POSITIVE_TRANSFER_TAX_STATUS_UNKNOWN')
    if any(ratios[k] is not None and number(ratios[k]) > 0 for k in RATIOS[1:]):
        if not review.get('allocation_rounding_evidence'):
            gaps.append('POSITIVE_SHARES_ROUNDING_NOT_RECORDED')

    conflicts = review.get('source_conflicts', [])
    unresolved = [c for c in conflicts if c.get('resolved') is not True]
    if review.get('unresolved_gross_amount_conflict') is True:
        gaps.append('GROSS_AMOUNT_CONFLICT_UNRESOLVED')
    if unresolved:
        gaps.append('RECORDED_SOURCE_CONFLICT_UNRESOLVED')

    declaration = review.get('all_associated_documents_reviewed')
    check(declaration is None or type(declaration) is bool, 'Invalid document attestation')
    if declaration is None:
        gaps.append('ALL_DOCUMENT_REVIEW_ATTESTATION_NOT_RECORDED')
    records = {d['announcement_id']: d for d in review.get('documents', [])}
    check(len(records) == len(review.get('documents', [])), 'Duplicate document review record')
    if legacy:
        records[review['source_id']] = dict(pages=review['pages'])
    required = candidate['document_ids']
    check(len(required) == len(set(required)) and set(records) <= set(required), 'Document scope mismatch')
    unavailable = set(review.get('unavailable_source_ids', []))
    docs = []
    for ident in required:
        check(ident in catalog, 'Missing document catalog entry')
        d, meta = records.get(ident, {}), catalog[ident]
        check(meta['symbol'] == candidate['symbol'], 'Document symbol mismatch')
        available = d.get('source_available')
        check(available is None or type(available) is bool, 'Invalid availability flag')
        if available is False:
            unavailable.add(ident)
        pages = [p['page'] for p in d.get('pages', [])]
        check(len(pages) == len(set(pages)) and all(type(p) is int and p > 0 for p in pages), 'Invalid page record')
        docs.append(dict(announcement_id=ident, title=meta['title'], source_role=meta.get('source_role'),
                         source_file=meta.get('source_file'), source_sha256=meta.get('source_sha256'),
                         catalog_status=meta.get('status'), catalog_error=meta.get('error'),
                         review_record_present=ident in records, source_available_declared=available,
                         recorded_pages=pages))
    check(unavailable <= set(required), 'Unavailable source outside event scope')
    missing_documents = [d['announcement_id'] for d in docs if not d['review_record_present']]
    if unavailable:
        gaps.append('ASSOCIATED_SOURCE_UNAVAILABLE')
    if missing_documents:
        gaps.append('ASSOCIATED_DOCUMENT_RECORD_MISSING')
    if declaration is True:
        check(not unavailable and not missing_documents and all(d['recorded_pages'] for d in docs),
              'Document attestation contradicts source records')

    complete = review.get('issuer_terms_complete') is True
    check((progress['review_state'] == 'ISSUER_TERMS_COMPLETE') == complete, 'Issuer state mismatch')
    check(progress['review_state'] in ('ISSUER_TERMS_COMPLETE', 'PARTIAL_SOURCE_FIELDS'), 'Unreviewed event')
    actual = {k: flag(progress.get(k)) for k in ('settlement_pass', 'account_allocation_verified', 'books_posted')}
    # This phase only inventories the frozen, uncertified accounts; it cannot promote a pass.
    check(all(v is False for v in actual.values()), 'Unexpected account certification in frozen progress')
    return dict(index=progress['index'], symbol=progress['symbol'], ex_date=progress['ex_date'],
                review_state=progress['review_state'], source_review=progress['source_review'],
                review_schema='LEGACY_V25' if legacy else 'FIELD_LEVEL',
                issuer_terms_complete_declared=complete, source_verified_ratios=dict(ratios),
                missing_ratios=[k for k in RATIOS if ratios[k] is None], dates=dates,
                tax=dict(initial_withholding_rate=initial, final_rates=rates,
                         bonus_tax_basis_per_share=tax.get('bonus_tax_basis_per_share'),
                         capital_transfer_tax_status=tax.get('capital_transfer_tax_status'),
                         tax_fields_recorded=not legacy),
                source_conflicts=conflicts, unresolved_source_conflicts=unresolved,
                unresolved_gross_amount_conflict=review.get('unresolved_gross_amount_conflict', False),
                all_associated_documents_reviewed_declared=declaration, documents=docs,
                unavailable_source_ids=sorted(unavailable), missing_document_record_ids=missing_documents,
                recorded_pages_are_not_independent_full_read_certification=True,
                public_evidence_gap_codes=sorted(gaps), account_evidence=actual,
                account_tax_deduction_verified=flag(review.get('actual_tax_payment_verified', review.get('account_cash_tax_verified'))),
                full_strategy_replay_qualified=False)


def build(spec, inputs):
    paths, expected = spec['paths'], spec['expected']
    progress, candidates, documents, cases = (inputs[paths[k]] for k in ('progress', 'events', 'documents', 'cases'))
    catalog = {d['announcement_id']: d for d in documents}
    check(len(catalog) == len(documents), 'Duplicate document catalog entry')
    indexed = {e['index']: e for e in candidates}
    check(len(indexed) == len(candidates) == expected['events'], 'Event count/duplicates')
    check([r['index'] for r in progress] == sorted(indexed), 'Dropped, duplicated or reordered progress')
    reviews = {}
    for path in {r['source_review'] for r in progress}:
        entries = inputs[path]['events']
        reviews[path] = {e['index']: e for e in entries}
        check(len(reviews[path]) == len(entries), 'Duplicate review event')
    events = [event_gaps(r, indexed[r['index']], reviews[r['source_review']][r['index']], catalog) for r in progress]
    by_index = {e['index']: e for e in events}
    case_map = {identity(c): c for c in cases}
    check(len(case_map) == len(cases) == expected['source_associations'], 'Source association count/duplicates')
    coverage = inputs[paths['coverage']]
    check(len(coverage) == expected['full_associations'], 'Full association count')
    check(len({identity(r) for r in coverage}) == len(coverage), 'Duplicate coverage association')
    check(len({(r['symbol'], r['ex_date']) for r in coverage}) == expected['full_observed_events'], 'Full event count')
    linked, seen, counts = [], set(), defaultdict(Counter)
    for i, row in enumerate(coverage):
        check(all(flag(row[k]) is False for k in ('account_allocation_verified', 'account_cash_tax_verified', 'full_strategy_replay_qualified')),
              'Unexpected account certification in coverage')
        case = case_map.get(identity(row))
        extra = dict(coverage_row=i, source_event_index=None, source_inventory_scope='OUTSIDE_216_EVENT_SOURCE_SCOPE',
                     source_review_state=None, public_evidence_gap_codes=None)
        if case is not None:
            check(case['event_index'] in by_index, 'Unknown case event')
            event = by_index[case['event_index']]
            check((case['symbol'], case['ex_date']) == (event['symbol'], event['ex_date']), 'Case event identity mismatch')
            check(case['model'] == row['model'], 'Case model mismatch')
            seen.add(identity(row)); counts[event['index']][row['model']] += 1
            extra.update(source_event_index=event['index'], source_inventory_scope='IN_216_EVENT_SOURCE_SCOPE',
                         source_review_state=event['review_state'], public_evidence_gap_codes=event['public_evidence_gap_codes'])
        linked.append(dict(row, **extra))
    check(seen == set(case_map), 'Dropped source association')
    check(set(counts) == set(by_index), 'Event without association')
    for event in events:
        event['associations_by_model'] = dict(counts[event['index']])
        event['associations'] = sum(counts[event['index']].values())
    total = sum((c for c in counts.values()), Counter())
    check(total['asr'] == expected['source_asr_associations'], 'ASR scope mismatch')
    states = Counter(e['review_state'] for e in events)
    known = sum(v is not None for e in events for v in e['source_verified_ratios'].values())
    check(states['ISSUER_TERMS_COMPLETE'] == expected['issuer_complete_events'] and
          states['PARTIAL_SOURCE_FIELDS'] == expected['partial_events'] and known == expected['known_ratio_fields'],
          'Frozen cumulative progress mismatch')
    queue = [dict(index=e['index'], symbol=e['symbol'], ex_date=e['ex_date'], source_review=e['source_review'],
                  public_evidence_gap_codes=e['public_evidence_gap_codes'],
                  account_evidence_still_required=True, full_replay_qualified=False) for e in events]
    summary = dict(name='asr', phase=spec['phase'], registration_commit=REGISTRATION, status='PAPER_ONLY_BLOCKED',
        source_events=len(events), source_associations=len(cases), source_associations_by_model=dict(total),
        full_associations=len(coverage), full_observed_events=expected['full_observed_events'],
        full_coverage_states=dict(Counter(r['state'] for r in coverage)), review_states=dict(states),
        verified_ratio_fields=known, missing_ratios=dict(Counter(k for e in events for k in e['missing_ratios'])),
        date_statuses={k:dict(Counter(e['dates'][k]['status'] for e in events)) for k in CLOCKS},
        public_evidence_gap_event_counts=dict(sorted(Counter(k for e in events for k in e['public_evidence_gap_codes']).items())),
        legacy_review_indices=[e['index'] for e in events if e['review_schema'] == 'LEGACY_V25'],
        all_document_review_attestations={k:sum(e['all_associated_documents_reviewed_declared'] is v for e in events)
                                         for k,v in [('true',True), ('false',False), ('not_recorded',None)]},
        unavailable_sources=[dict(index=e['index'], symbol=e['symbol'], announcement_id=d)
                             for e in events for d in e['unavailable_source_ids']],
        account_allocation_unverified_events=sum(e['account_evidence']['account_allocation_verified'] is not True for e in events),
        source_complete_is_not_account_or_full_replay_certification=True,
        initial_traversal_only=True, all_event_terms_complete=False,
        new_source_fields_verified=0, new_settlement_passes=0, original_overdue_batches_closed=0,
        model_retrained=False, new_market_backtest=False, new_pnl_computed=False, qualified_win_rate=None,
        real_brokerage_reconciliation=False, real_settlement_error_cny=None, live_trading_approved=False,
        network_requests=0, inputs_sha256=spec['inputs_sha256'])
    return events, linked, queue, summary


def load_inputs(root=ROOT):
    raw = (root/SPEC).read_bytes()
    check(raw == subprocess.check_output(['git', 'show', REGISTRATION+':'+SPEC], cwd=root), 'Registration changed')
    spec = json.loads(raw)
    inputs = {}
    for path, expected in spec['inputs_sha256'].items():
        data = (root/path).read_bytes()
        check(digest(data) == expected, 'Frozen input changed: '+path)
        if path.endswith('.json'):
            inputs[path] = json.loads(data)
        elif path.endswith('.csv'):
            inputs[path] = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
    return spec, inputs


def write_json(path, obj):
    with path.open('x') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write('\n')


def publish():
    spec, inputs = load_inputs()
    events, associations, queue, summary = build(spec, inputs)
    directory = ROOT/'reports_v3/asr_v32'
    directory.mkdir(exist_ok=False)
    for name, obj in [('event_gaps.json', events), ('repair_queue.json', queue)]:
        write_json(directory/name, obj)
    table = []
    for e in events:
        row = {k:e[k] for k in ('index', 'symbol', 'ex_date', 'review_state', 'review_schema', 'associations', 'source_review')}
        row.update(e['source_verified_ratios'])
        for k in CLOCKS:
            row[k] = e['dates'][k]['value']; row[k+'_status'] = e['dates'][k]['status']
        row['all_associated_documents_reviewed_declared'] = e['all_associated_documents_reviewed_declared']
        row['public_evidence_gap_codes'] = json.dumps(e['public_evidence_gap_codes'], ensure_ascii=False)
        table.append(row)
    with (directory/'event_gaps.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(table[0])); writer.writeheader(); writer.writerows(table)
    with (directory/'association_gaps.csv').open('x', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(associations[0])); writer.writeheader()
        for row in associations:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k,v in row.items()})
    summary['source_sha256'] = {str(Path(__file__).relative_to(ROOT)):digest(Path(__file__).read_bytes())}
    summary['output_sha256'] = {str(p.relative_to(ROOT)):digest(p.read_bytes()) for p in sorted(directory.iterdir())}
    write_json(directory/'summary.json', summary)
    print(json.dumps({k:v for k,v in summary.items() if not k.endswith('sha256')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    publish()
