"""Read-only full-population audit and frozen-policy reproduction for v35."""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ.setdefault('VECLIB_MAXIMUM_THREADS', '1')

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
import json
import subprocess
import time

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, top_predictions
from asr_universe_v8 import load_spec
from asr_validation_v11 import NAMES, SCORE_ATOL, score_decisions
from holding_tax_v20 import validate_event
from run_asr_validation_v11 import build_panel, model_folds, parity_with_original, verify_inputs

OUT = ROOT/'data_research/asr_v35'
PUB = ROOT/'reports_v3/asr_v35'
INPUT = ROOT/'data_research/asr_v8'
REGISTRATIONS = {
    'research/asr_v35_execution_registration.json': 'adc130e',
    'research/asr_v35_input_extension.json': '9cb1ebc',
    'research/asr_v35_publication_metadata.json': '0665f88',
}


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def registered_inputs():
    hashes = {}
    for name, commit in REGISTRATIONS.items():
        frozen = subprocess.check_output(['git', 'show', f'{commit}:{name}'], cwd=ROOT)
        if frozen != (ROOT/name).read_bytes():
            raise ValueError('Registration differs from committed version: '+name)
        hashes[name] = sha(ROOT/name)
        for source, expected in json.loads(frozen)['inputs_sha256'].items():
            if source in hashes and hashes[source] != expected:
                raise ValueError('Conflicting registered hashes: '+source)
            if sha(ROOT/source) != expected:
                raise ValueError('Changed registered input: '+source)
            hashes[source] = expected
    return hashes


def audit_bars(args):
    r, sessions, interval = args
    path = INPUT/r['bars']['file']
    if sha(path) != r['bars']['sha256']:
        raise ValueError('Changed bars: '+r['symbol'])
    b = pd.read_parquet(path)
    if b.date.isna().any() or b.date.duplicated().any() or not b.date.is_monotonic_increasing:
        raise ValueError('Invalid date index: '+r['symbol'])
    active = b.candidate_interval.eq(True)
    expected = b.date.ge(pd.Timestamp(interval['candidate_from']))
    end = interval['candidate_until_exclusive']
    if pd.notna(end):
        expected &= b.date.lt(pd.Timestamp(end))
    if not active.equals(expected):
        raise ValueError('Identity interval mismatch: '+r['symbol'])
    errors = []
    for side in ['open', 'high', 'low', 'close']:
        raw, adjusted = b['raw_'+side].to_numpy(), b[side].to_numpy()
        errors.append(int((~np.isclose(raw*b.adjust_factor, adjusted, rtol=1e-6, atol=1e-6, equal_nan=True)).sum()))
    inside = b[active & b.date.between(sessions[0], sessions[-1])]
    covered = sessions[(sessions >= inside.date.min()) & (sessions <= inside.date.max())]
    factor = b.adjust_factor/b.adjust_factor.shift()-1
    change = active & b.date.between(sessions[0], sessions[-1]) & factor.abs().gt(1e-5)
    changes = [dict(symbol=r['symbol'], observed_date=str(d.date()), relative_change=float(v))
               for d, v in zip(b.loc[change, 'date'], factor[change])]
    row = dict(symbol=r['symbol'], rows=len(b), candidate_rows=int(active.sum()),
        first=str(b.date.min().date()), last=str(b.date.max().date()), raw_adjusted_mismatches=sum(errors),
        source_invalid_rows=int((~inside.source_row_valid.eq(True)).sum()),
        st_unknown_rows=int(inside.is_st.isna().sum()), suspended_unknown_rows=int(inside.is_suspended.isna().sum()),
        pit_unknown_rows=int(inside.pit_eligible.isna().sum()),
        missing_sessions_inside_observed_span=len(covered.difference(inside.date)),
        material_factor_changes=len(changes), strict_pit_eligible=bool(interval['strict_pit_eligible']),
        snapshot_status=interval['snapshot_status'], bars_sha256=r['bars']['sha256'])
    if sum(errors):
        raise ValueError('Raw/adjusted mismatch: '+r['symbol'])
    return row, changes


def normalize_events(catalog):
    """Keep unknowns; only explicit, nonconflicting positive pure-cash terms pass."""
    metadata = {str(d['announcement_id']): d for d in
                json.loads((ROOT/'reports_v3/asr_v24/documents_revised.json').read_text())}
    reviews, sources, alternatives = {}, {}, {}
    for name in ['research/asr_v19_reviewed_primary.json', 'research/asr_v20_reviewed_tax.json',
                 'research/asr_v21_reviewed_terms.json']:
        for row in json.loads((ROOT/name).read_text())['events']:
            event, source = row['event'], row['source']
            if sha(ROOT/source['file']) != source['sha256']:
                raise ValueError('Changed reviewed primary source')
            key = (event['symbol'], event['ex_date'])
            alternatives.setdefault(key, []).append((dict(event), name))
    progress = json.loads((PUB.parent/'asr_v34/term_review_progress.json').read_text())
    for row in progress:
        name = row['source_review']
        if name not in sources:
            sources[name] = json.loads((ROOT/name).read_text())
        e = next(e for e in sources[name]['events'] if e['index'] == row['index'])
        key = (e['symbol'], e['ex_date'])
        reviews[key] = dict(index=e['index'], source_review=name, complete=e.get('issuer_terms_complete', False))
        fields, tax = e['fields'], e['tax_terms']
        candidate = dict(event_id=f'v35_{e["symbol"]}_{e["ex_date"]}', symbol=e['symbol'],
            record_date=e['record_date'], ex_date=e['ex_date'],
            cash_per_share=fields['gross_cash_per_share']['value'],
            bonus_per_share=fields['bonus_per_share']['value'],
            transfer_per_share=fields['transfer_per_share']['value'],
            pay_date=fields['cash_pay_date_announced']['value'], primary_verified=True)
        docs = []
        for d in e['documents']:
            if d.get('source_file') and d.get('source_sha256'):
                if sha(ROOT/d['source_file']) != d['source_sha256']:
                    raise ValueError('Changed field-level reviewed source')
                m = metadata.get(str(d['announcement_id']), d)
                published = m.get('published_date')
                if published:
                    docs.append((published, d['source_sha256']))
        if docs:
            candidate['announcement_date'], candidate['primary_sha256'] = max(docs)
        candidate['announced_net_cash_per_share'] = tax.get('initial_net_cash_per_share_announced')
        supplements = tax.get('supplement_per_share_announced')
        if isinstance(supplements, dict):
            candidate['announced_short_supplement_per_old_share'] = supplements.get('one_month_inclusive')
        # Never reconstruct legacy source coefficients from rounded tax numbers.
        alternatives.setdefault(key, []).append((candidate, name))
    usable, details = {}, {}
    terms = ['record_date', 'pay_date', 'cash_per_share', 'bonus_per_share', 'transfer_per_share']
    for key, choices in alternatives.items():
        valid, reasons = [], []
        conflict = False
        for field in terms:
            values = {str(Decimal(str(e[field]))) if field.endswith('per_share') else str(e[field])
                      for e, _ in choices if e.get(field) is not None}
            if len(values) > 1:
                conflict = True
                reasons.append('SOURCE_CONFLICT:'+field)
        for event, source in choices:
            try:
                valid.append((validate_event(event), source))
            except (ValueError, TypeError, KeyError) as exc:
                reasons.append(str(exc))
        # Latest field-level unknowns must not silently be overwritten by older fixtures.
        if key in reviews and not reviews[key]['complete']:
            reasons.append('LATEST_REVIEW_INCOMPLETE')
            valid = []
        if valid and not conflict:
            event, source = valid[-1]
            event['evidence_reviews'] = sorted({s for _, s in valid})
            usable[key] = event
        details[key] = dict(reviews=sorted({s for _, s in choices}), reasons=sorted(set(reasons)),
                            latest=reviews.get(key))
    rows = []
    for r in catalog.to_dict('records'):
        key = (r['symbol'], r['ex_date'])
        event = usable.get(key)
        if event and (pd.isna(r['record_date']) or r['record_date'] != event['record_date']):
            event = None
        rows.append(dict(**r, cash_adapter_ready=event is not None,
            normalized_event_id=event['event_id'] if event else None,
            evidence_details_json=json.dumps(details.get(key, {}), ensure_ascii=False)))
    # An event absent from the canonical catalog still needs explicit tracking.
    catalog_keys = set(zip(catalog.symbol, catalog.ex_date))
    for key in usable.keys()-catalog_keys:
        event = usable[key]
        rows.append(dict(symbol=key[0], ex_date=key[1], record_date=event['record_date'],
            action_type_v13='cash_dividend', cash_adapter_ready=True,
            normalized_event_id=event['event_id'], evidence_details_json=json.dumps(details[key])))
    return pd.DataFrame(rows), list(usable.values())


def run():
    started = time.monotonic()
    if (PUB/'input_readiness.json').exists():
        raise FileExistsError('Successful v35 input audit already exists')
    hashes = registered_inputs()
    previous, manifest = verify_inputs(json.loads((ROOT/'research/asr_v11_validation.json').read_text()))
    sessions = calendar()
    assert len(sessions) == 3350 and len(sessions[::5]) == 670
    records = [r for r in manifest['results'] if r['ok'] and r['symbol'] not in load_spec()['excluded_quality']]
    assert len(records) == 3413
    intervals = pd.read_csv(ROOT/'reports_v3/asr_v7/identity_intervals.csv').set_index('symbol')
    print('AUDIT all3490 outcomes and3413 retained instruments', flush=True)
    rows, changes = [], []
    with ProcessPoolExecutor(max_workers=4) as pool:
        for row, observed in pool.map(audit_bars, [(r, sessions, intervals.loc[r['symbol']].to_dict()) for r in records], chunksize=8):
            rows.append(row)
            changes.extend(observed)
    PUB.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(PUB/'instrument_readiness.csv', index=False)
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv')
    readiness, events = normalize_events(catalog)
    readiness.to_csv(PUB/'event_readiness.csv', index=False)
    write_new(OUT/'cash_events.json', events)
    observed = pd.DataFrame(changes)
    mappings = {}
    for r in catalog.to_dict('records'):
        # A suspended delayed factor observation maps back to its canonical ex-date.
        dates = str(r['factor_observed_dates']).split('|') if pd.notna(r['factor_observed_dates']) else [r['ex_date']]
        for d in dates:
            mappings.setdefault((r['symbol'], d), []).append(r['ex_date'])
    observed['catalog_ex_dates_json'] = [json.dumps(mappings.get((r.symbol, r.observed_date), [])) for r in observed.itertuples()]
    observed['catalog_mapped'] = observed.catalog_ex_dates_json.ne('[]')
    observed.to_csv(PUB/'factor_observations.csv', index=False)
    coverage = pd.read_csv(ROOT/'reports_v3/asr_v24/coverage.csv')
    coverage.to_csv(PUB/'retained_associations.csv', index=False)
    assert len(coverage) == 2038 and len(coverage[['symbol', 'ex_date']].drop_duplicates()) == 662
    cases = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())['exit_cases']
    panel, columns, speed = build_panel(records, sessions, cases)
    folds = model_folds(sessions)
    parity = parity_with_original(panel, columns, folds)
    scores = score_decisions(panel, columns, folds)
    original = pd.read_parquet(ROOT/'data_research/asr_v11/scores.parquet')
    pd.testing.assert_frame_equal(scores[['date', 'symbol']], original[['date', 'symbol']], check_exact=True)
    errors = {}
    for name in NAMES:
        tolerance = SCORE_ATOL if name == 'ridge' else 0.
        if not np.allclose(scores[name], original[name], rtol=0, atol=tolerance, equal_nan=True):
            raise AssertionError('v11 score parity: '+name)
        finite = scores[name].notna()
        errors[name] = float((scores.loc[finite, name]-original.loc[finite, name]).abs().max()) if finite.any() else 0.
        pd.testing.assert_frame_equal(top_predictions(scores, name, sessions)[['date', 'symbol']],
            top_predictions(original, name, sessions)[['date', 'symbol']], check_exact=True)
    scores.to_parquet(OUT/'scores.parquet', index=False)
    old_hashes = {str(INPUT/'results'/name): h for name, h in previous['all_output_sha256'].items()}
    v11 = json.loads((ROOT/'reports_v3/asr_v11/summary.json').read_text())
    old_hashes.update({str(ROOT/'data_research/asr_v11'/name): h for name, h in v11['all_output_sha256'].items()})
    write_new(OUT/'old_output_hashes.json', old_hashes)
    instrument = pd.DataFrame(rows)
    result = dict(phase='v35-common-account-input-audit', generated_at=datetime.now(timezone.utc).isoformat(),
        status='PASS_FOR_DIAGNOSTIC_EXECUTION_WITH_EVENT_INTERRUPTS', inputs_sha256=hashes,
        sessions=len(sessions), signal_sessions=len(sessions[::5]), start=str(sessions[0].date()), cutoff=str(sessions[-1].date()),
        collection_outcomes=len(manifest['results']), quality_retained_instruments=len(records),
        successful_collection=sum(r['ok'] for r in manifest['results']), original_parity=parity,
        v11_score_rows=len(scores), v11_all_four_scores_and_top20_parity=True, score_errors=errors,
        canonical_events=len(catalog), event_readiness_rows=len(readiness), pure_cash_adapter_events=len(events),
        material_factor_observations=len(observed), unindexed_factor_observations=int((~observed.catalog_mapped).sum()),
        old_observed_events=662, old_associations=len(coverage), raw_adjusted_mismatches=int(instrument.raw_adjusted_mismatches.sum()),
        missing_sessions_inside_observed_spans=int(instrument.missing_sessions_inside_observed_span.sum()),
        pit_unknown_rows=int(instrument.pit_unknown_rows.sum()), strict_pit_qualified=False,
        hard_unknowns=['Unreviewed action magnitudes/record dates', 'Unsupported noncash/rights/identity actions'],
        scenario_assumptions=['Historical fees as registered', 'Opening fills/capacity', 'Close payment and simulated tax debit'],
        broker_only=['Actual account credits, allocation and debit reconciliation'],
        model_retrained=False, parameter_search=False, qualified_win_rate=None, live_trading_approved=False,
        speed=speed, elapsed_seconds=time.monotonic()-started)
    result['output_sha256'] = {str(p.relative_to(ROOT)): sha(p) for p in [
        PUB/'instrument_readiness.csv', PUB/'event_readiness.csv', PUB/'factor_observations.csv',
        PUB/'retained_associations.csv', OUT/'scores.parquet', OUT/'cash_events.json', OUT/'old_output_hashes.json']}
    write_new(PUB/'input_readiness.json', result)
    print(json.dumps({k:v for k,v in result.items() if k not in ['inputs_sha256', 'output_sha256']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'input_failure_{time.time_ns()}.json', dict(error=repr(exc)))
        raise
