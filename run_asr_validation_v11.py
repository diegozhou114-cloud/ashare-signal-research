"""Execute the preregistered fixed-rule comparison without touching old results."""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ.setdefault('VECLIB_MAXIMUM_THREADS', '1')

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import time

import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_replay_v8 import (DATA as INPUT, calendar, load_fold, paired_bootstrap,
                           top_predictions, verified_manifest)
from asr_universe_v8 import load_spec
from asr_settlement_v9 import holding_exposures
from asr_validation_v11 import (NAMES, SCORE_ATOL, assert_decision_invariance,
    decision_features, entry_overlay, genuine_settlement_gate, perturb_future, risk_mask,
    score_decisions)
from audit_research_run import audit
from execution_v3 import _prepare
from research_execution import simulate_batches

SPEC = ROOT/'research/asr_v11_validation.json'
OUT = ROOT/'data_research/asr_v11'
PUB = ROOT/'reports_v3/asr_v11'


def verify_inputs(spec):
    for name, expected in spec['inputs_sha256'].items():
        if sha(ROOT/name) != expected:
            raise ValueError('Changed registered input: ' + name)
    previous = json.loads((ROOT/'reports_v3/asr_v8/summary.json').read_text())
    for name, expected in previous['source_sha256'].items():
        if sha(ROOT/name) != expected:
            raise ValueError('Changed frozen implementation: ' + name)
    for name, expected in previous['all_output_sha256'].items():
        if sha(INPUT/'results'/name) != expected:
            raise ValueError('Changed original account or prediction: ' + name)
    if sha(ROOT/'models_v3/bundle.joblib') != previous['frozen_model_sha256']:
        raise ValueError('Changed production model')
    for fold in previous['model_folds']:
        if sha(ROOT/fold['file']) != fold['sha256']:
            raise ValueError('Changed historical weight')
    evidence = json.loads((ROOT/'reports_v3/asr_v10/summary.json').read_text())
    for name, expected in evidence['evidence_sha256'].items():
        if sha(ROOT/name) != expected:
            raise ValueError('Changed prior evidence: ' + name)
    supplement = json.loads((ROOT/'reports_v3/asr_v10/action_supplement.json').read_text())
    for name, expected in supplement['output_sha256'].items():
        if sha(ROOT/name) != expected:
            raise ValueError('Changed event catalog: ' + name)
    return previous, verified_manifest()


def build_job(args):
    record, sessions, legacy_spec, cases, kind, cutoff = args
    started = time.monotonic()
    path = INPUT/record['bars']['file']
    if sha(path) != record['bars']['sha256']:
        raise ValueError('Changed normalized source')
    bars = pd.read_parquet(path)
    read_seconds = time.monotonic() - started
    if kind == 'truncate':
        bars = bars[bars.date.le(pd.Timestamp(cutoff))]
    elif kind == 'perturb':
        bars = perturb_future(bars, cutoff)
        # A newly supplied future notice must not censor an earlier candidate.
        cases = cases + [dict(symbol=record['symbol'], delisting_period_start='2099-01-01',
            delisting_period_published_date=str((pd.Timestamp(cutoff) + pd.Timedelta(days=1)).date()))]
    x, columns = decision_features(bars, record['symbol'], sessions, legacy_spec, cases)
    return x, columns, read_seconds, time.monotonic() - started - read_seconds


def build_panel(records, sessions, cases, kind='baseline', cutoff=None):
    started = time.monotonic()
    parts, columns, read_cpu, feature_cpu = [], None, 0., 0.
    args = [(r, sessions, load_spec(), cases, kind, cutoff) for r in records]
    with ProcessPoolExecutor(max_workers=load_spec()['compute_workers']) as pool:
        for i, (x, cols, read_time, feature_time) in enumerate(pool.map(build_job, args, chunksize=8), 1):
            if columns is not None and columns != cols:
                raise ValueError('Inconsistent feature order')
            columns = cols
            if len(x):
                parts.append(x)
            read_cpu += read_time
            feature_cpu += feature_time
            if i % 512 == 0:
                print('FEATURES', kind, cutoff, i, '/', len(records), flush=True)
    if not parts:
        raise ValueError('No decision inputs')
    panel = pd.concat(parts, ignore_index=True).sort_values(['date', 'symbol']).reset_index(drop=True)
    return panel, columns, dict(wall_seconds=time.monotonic()-started,
        sum_worker_read_check_seconds=read_cpu, sum_worker_feature_seconds=feature_cpu,
        workers=load_spec()['compute_workers'], instruments=len(records), decision_rows=len(panel))


def model_folds(sessions):
    folds = []
    for start in pd.date_range('2013-01-01', load_spec()['cutoff'], freq='2QS-JAN'):
        models = {}
        for name, file in [('asr', 'lightgbm_full66_h5'), ('ridge', 'linear_full66_h5')]:
            bundle, _ = load_fold(file, start, sessions)
            models[name] = bundle['model']
            if len(bundle['features']) != 66:
                raise ValueError('Changed original feature contract')
        folds.append((start, start + pd.DateOffset(months=6), models))
    return folds


def parity_with_original(panel, columns, folds):
    manifest = json.loads((INPUT/'feature_manifest.json').read_text())
    groups = panel.groupby('symbol', sort=False).indices
    checked = 0
    for record in manifest['results']:
        path = INPUT/record['file']
        if sha(path) != record['sha256']:
            raise ValueError('Changed original feature cache')
        fields = ['date', 'symbol', *columns, 'turnover20']
        original_features = pd.read_parquet(path, columns=fields).sort_values('date').reset_index(drop=True)
        actual_features = panel.iloc[groups.get(record['symbol'], [])][fields].sort_values('date').reset_index(drop=True)
        pd.testing.assert_frame_equal(actual_features, original_features, check_exact=True)
        checked += len(actual_features)
    actual = score_decisions(panel, columns, folds, apply_risk=False)
    original = pd.read_parquet(INPUT/'results/predictions.parquet').sort_values(['date', 'symbol']).reset_index(drop=True)
    pd.testing.assert_frame_equal(actual[['date', 'symbol']], original[['date', 'symbol']], check_exact=True)
    errors = {}
    for name in ('asr', 'ridge'):
        if not np.allclose(actual[name], original[name], rtol=0, atol=SCORE_ATOL if name == 'ridge' else 0.):
            raise AssertionError('Original frozen predictions not reproduced: ' + name)
        errors[name] = float(np.max(np.abs(actual[name] - original[name])))
    for name in ('asr', 'ridge'):
        pd.testing.assert_frame_equal(top_predictions(actual, name, calendar())[['date', 'symbol']],
            top_predictions(original, name, calendar())[['date', 'symbol']], check_exact=True)
    return dict(status='PASS', candidate_rows=len(actual), all66_feature_rows_exactly_equal=checked,
                all_original_top20_members_and_order_equal=True, max_abs_score_error=errors)


def settlement_inventory():
    old = pd.read_csv(ROOT/'reports_v3/asr_v10/reviewed_event_priority.csv')
    old.loc[~old.primary_event_verified].sort_values(['ex_date', 'symbol']).to_csv(PUB/'legacy_unverified_actions.csv', index=False)
    old.loc[old.record_date.isna()].sort_values(['ex_date', 'symbol']).to_csv(PUB/'legacy_missing_record_dates.csv', index=False)
    return dict(gate=genuine_settlement_gate(), legacy_observed_events=len(old),
        legacy_primary_verified=int(old.primary_event_verified.sum()),
        legacy_primary_unverified=int((~old.primary_event_verified).sum()),
        legacy_missing_record_dates=int(old.record_date.isna().sum()),
        inventory_is_complete=False, new_primary_evidence_added=0)


def run():
    started = time.monotonic()
    spec = json.loads(SPEC.read_text())
    old, manifest = verify_inputs(spec)
    OUT.mkdir(exist_ok=False)
    PUB.mkdir(parents=True, exist_ok=True)
    sessions = calendar()
    cases = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())['exit_cases']
    notices = [dict(symbol=c['symbol'], published_date=c['delisting_period_published_date'],
        declared_period_start=c['delisting_period_start'], source_urls='|'.join(r['url'] for r in c['primary_refs']))
        for c in cases if c.get('delisting_period_start') and c.get('delisting_period_published_date')]
    pd.DataFrame(notices).to_csv(PUB/'risk_notices.csv', index=False)
    settlement = settlement_inventory()
    dump(PUB/'qualification.json', settlement)
    records = [r for r in manifest['results'] if r['ok'] and r['symbol'] not in load_spec()['excluded_quality']]
    panel, columns, speed = build_panel(records, sessions, cases)
    folds = model_folds(sessions)
    # Compare actual feature names/order, not merely their number.
    check, _ = load_fold('lightgbm_full66_h5', folds[0][0], sessions)
    if columns != check['features']:
        raise ValueError('Original model feature order changed')
    parity = parity_with_original(panel, columns, folds)
    t = time.monotonic()
    scores = score_decisions(panel, columns, folds)
    speed['all_four_strategy_score_seconds'] = time.monotonic()-t
    scores.to_parquet(OUT/'scores.parquet', index=False, compression='zstd')
    panel.loc[panel.risk_blocked, ['date', 'symbol']].to_csv(PUB/'excluded_signal_candidates.csv', index=False)
    checks = []
    for cutoff in spec['causality_audit']['cutoffs']:
        for kind in ('truncate', 'perturb'):
            other, other_columns, timing = build_panel(records, sessions, cases, kind, cutoff)
            if columns != other_columns:
                raise ValueError('Audit changed feature contract')
            other_scores = score_decisions(other, columns, folds)
            try:
                result = assert_decision_invariance(panel, other, scores, other_scores, cutoff, sessions)
            except (AssertionError, ValueError) as error:
                checks.append(dict(kind=kind, cutoff=cutoff, status='FAIL', error=str(error)[:2000]))
                dump(PUB/'causality_audit.json', dict(status='FAIL', checks=checks))
                raise
            checks.append(dict(kind=kind, cutoff=cutoff, timing=timing, **result))
            dump(PUB/'causality_audit.json', dict(status='PASS', checks=checks,
                scope='Frozen normalized input snapshots; no complete upstream vintage/PIT certification'))
            del other, other_scores
            print('CAUSALITY PASS', cutoff, kind, result['decision_rows'], flush=True)
    del panel, folds
    selections = {name: top_predictions(scores, name, sessions) for name in NAMES}
    symbols = set().union(*(set(p.symbol) for p in selections.values()))
    frames = {r['symbol']: entry_overlay(pd.read_parquet(INPUT/r['bars']['file']), r['symbol'], cases)
              for r in records if r['symbol'] in symbols}
    prepared = _prepare(frames, sorted(symbols))
    del frames
    runs, yearly, exposures, overdue = [], [], [], []
    batches_5bp = {}
    catalog = pd.read_csv(ROOT/'data_research/asr_v10/supplemented_event_catalog.csv')
    # The new six primary events are marked only at their exact issuer/ex-date.
    reviewed = pd.read_csv(ROOT/'reports_v3/asr_v10/reviewed_event_priority.csv')
    primary_keys = set(zip(reviewed.loc[reviewed.primary_event_verified, 'symbol'],
                           reviewed.loc[reviewed.primary_event_verified, 'ex_date']))
    catalog.loc[[key in primary_keys for key in zip(catalog.symbol, catalog.ex_date)], 'primary_event_verified'] = True
    for name, selection in selections.items():
        selection.to_csv(OUT/(name+'__selection.csv'), index=False)
        for slip in spec['execution']['slippage_bps']:
            config = {k: v for k, v in spec['execution'].items() if k not in ['horizon', 'slippage_bps', 'mode', 'settlement']}
            config['slippage_bps'] = slip
            metrics, e, o, b = simulate_batches(selection, prepared, sessions, 5, config, mode='diagnostic')
            for row in b.itertuples():
                if risk_mask(row.symbol, [row.signal_date, row.entry_date], cases).any():
                    raise AssertionError('Risk-overlay buy escaped execution gate')
            key = name+'__'+str(slip)+'bps'
            for suffix, frame in [('equity', e), ('orders', o), ('batches', b)]:
                frame.to_csv(OUT/(key+'__'+suffix+'.csv'), index=False)
            runs.append(dict(id=key, name=name, slippage_bps=slip, metrics=metrics))
            late = b[(~b.closed) & b.get('overdue', pd.Series(False, index=b.index)).fillna(False)].copy()
            late['account'] = key
            overdue.append(late)
            late_mark = float(late.open_value.sum()) if len(late) else 0.
            terminal = float(e.equity.iloc[-1])
            metrics.update(terminal_marked_equity_cny=terminal, overdue_marked_value_cny=late_mark,
                overdue_marked_fraction=late_mark/terminal,
                terminal_overdue_zero_recovery_stress_cny=terminal-late_mark,
                actual_overdue_recovery_verified=False)
            exposed = holding_exposures(catalog, b, sessions[-1])
            exposed['account'] = key
            exposures.append(exposed)
            if slip == 5:
                batches_5bp[name] = b
                for year, ys in e.groupby(e.date.dt.year):
                    closed = b[b.closed & pd.to_datetime(b.entry_date).dt.year.eq(year)]
                    before = e.loc[e.date.lt(ys.date.min()), 'nav']
                    base = before.iloc[-1] if len(before) else 1.
                    yearly.append(dict(name=name, year=int(year), closed_batches=len(closed),
                        win_rate=float(closed.net_return.gt(0).mean()) if len(closed) else None,
                        mean_net_return=float(closed.net_return.mean()) if len(closed) else None,
                        account_year_return=float(ys.nav.iloc[-1]/base-1)))
            print('ACCOUNT', key, metrics['closed_batches'], metrics['win_rate'], metrics['max_drawdown'], flush=True)
    if len(runs) != spec['evaluation']['expected_accounts']:
        raise AssertionError('Missing registered account')
    pd.DataFrame(yearly).to_csv(PUB/'yearly_5bps.csv', index=False)
    pd.concat(overdue, ignore_index=True).to_csv(PUB/'overdue_all_costs.csv', index=False)
    exposures = pd.concat(exposures, ignore_index=True)
    exposures.to_csv(OUT/'holding_event_exposures.csv', index=False)
    unique = exposures.drop_duplicates(['symbol', 'ex_date']).sort_values(['ex_date', 'symbol'])
    unique.to_csv(PUB/'new_account_event_priority.csv', index=False)
    settlement['new_account_observed_events'] = len(unique)
    settlement['new_account_primary_verified'] = int(unique.primary_event_verified.sum())
    settlement['new_account_unverified_events'] = int((~unique.primary_event_verified).sum())
    settlement['new_account_missing_record_dates'] = int(unique.record_date.isna().sum())
    dump(PUB/'qualification.json', settlement)
    result = dict(name='asr', phase=spec['phase'], status='DIAGNOSTIC_ONLY_PIT_PHYSICAL_SETTLEMENT_BLOCKED',
        generated_at=datetime.now(timezone.utc).isoformat(), spec_sha256=sha(SPEC),
        preregistration_commit='5572923', historical_results_already_observed=True,
        numeric_amendment_sha256=sha(ROOT/'research/asr_v11_numeric_validation.json'),
        qualified_win_rate=None, live_trading_approved=False, model_retrained=False,
        new_factor_candidates=0, original66_unchanged=True, fixed_rule_challengers=2,
        original_prediction_parity=parity, risk_notices=len(notices), risk_overlay_complete=False,
        scheduled_signal_dates=len(sessions[::5]), sessions=len(sessions),
        causality=dict(status='PASS', checks=len(checks), instruments=len(records)),
        speed=speed, settlement=settlement, runs=runs,
        comparisons={name+'_minus_asr': paired_bootstrap(batches_5bp[name], batches_5bp['asr'], sessions)
                     for name in NAMES if name != 'asr'},
        source_sha256={p: sha(ROOT/p) for p in ['asr_validation_v11.py', 'run_asr_validation_v11.py']},
        frozen_model_sha256=sha(ROOT/'models_v3/bundle.joblib'),
        old_accounts_preserved=12, old_output_hashes_preserved=len(old['all_output_sha256']),
        original_history_weights_preserved=len(old['model_folds']),
        elapsed_seconds=time.monotonic()-started,
        all_output_sha256={p.name: sha(p) for p in OUT.iterdir() if p.is_file()})
    dump(OUT/'metadata.json', result)
    result['ledger_audit'] = audit(OUT)
    verify_inputs(spec)
    dump(PUB/'summary.json', result)
    rows = [dict(name=r['name'], slippage_bps=r['slippage_bps'], **r['metrics']) for r in runs]
    pd.DataFrame(rows).drop(columns=['config', 'blocked_reasons']).to_csv(PUB/'all_accounts.csv', index=False)
    print('COMPLETE', result['elapsed_seconds'], 'seconds; no promotion', flush=True)
    return result


if __name__ == '__main__':
    run()
