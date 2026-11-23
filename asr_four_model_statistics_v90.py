"""Prospective paired four-model quote cohorts; never a model promotion gate."""
import argparse
from datetime import datetime, timezone
from itertools import combinations
import hashlib
import json

import numpy as np
import pandas as pd

import asr_four_model_forward_v86 as forward
import asr_four_model_observation_v86 as observation
import asr_four_model_gate_v87 as gate
from asr_cohort_statistics_v57 import hac_mean_se, selection_turnover
from asr_forward_akshare_v80 import ROOT, checked, committed, current_context, read, sha, target_window, write_json
from asr_quote_eval_v81 import calendar_extension, quote_target, risk_vintage, stamp

PROTOCOL = 'research/asr_v90_four_model_statistics.json'
PAIRS = tuple(combinations(forward.MODELS, 2))


def load_settings():
    committed(ROOT / PROTOCOL)
    settings = read(PROTOCOL)
    for path, digest in settings['frozen_sha256'].items():
        checked(path, digest)
    registry = forward.load_registry()
    if (settings['models'] != list(forward.MODELS) or settings['anchor'] != registry['earliest_signal_date']
        or settings['top_k'] != registry['top_k'] or settings['horizons'] != registry['horizons'] or settings['primary_horizon'] != 5
        or settings['cohort_spacing_benchmark_sessions'] != 5
        or settings['minimum_observation_sessions'] != read(settings['inherited_statistics'])['minimum_observation_sessions']):
        raise ValueError('Changed registered comparison design')
    return settings


def scheduled_dates(sessions, settings):
    if not sessions or sessions != sorted(set(sessions)):
        raise ValueError('Need an ordered unique observed calendar')
    anchor = settings['anchor']
    if sessions[-1] < anchor:
        return []
    if anchor not in sessions:
        raise ValueError('Fixed prospective anchor missing from observed calendar')
    return sessions[sessions.index(anchor)::settings['cohort_spacing_benchmark_sessions']]


def first_mature_observation(observations, signal_day, sessions, horizon):
    """Choose availability, never quote completeness, sign, or return magnitude."""
    if target_window(signal_day, sessions, horizon)['status'] != 'QUOTE_WINDOW_OBSERVED':
        return None
    eligible = [row for row in observations if row[1]['day'] <= sessions[-1]
        and target_window(signal_day, row[1]['sessions'], horizon)['status'] == 'QUOTE_WINDOW_OBSERVED']
    return min(eligible, key=lambda row: (stamp(row[1]['observed_at']), sha(row[0]))) if eligible else None


def verified_cohort(protocol, sessions, settings):
    profile, _ = forward.load_profile(protocol)
    if stamp(profile['registered_at']) < stamp(settings['registered_at']):
        raise ValueError('Cohort predates prospective statistics registration')
    public, data = ROOT / profile['report_directory'], ROOT / profile['data_directory']
    if not (ROOT / profile['signal']).exists():
        failure = public / 'failed_capture.json'
        if failure.exists():
            committed(failure)
        return dict(protocol=protocol,
            status='SOURCE_INCOMPLETE_NO_SIGNAL' if failure.exists() else 'REGISTERED_NO_SIGNAL',
            selections=None, horizons={}, capture_evidence_sha256={str(p.relative_to(ROOT)): sha(p)
                for root in (public, data) for p in sorted(root.rglob('*')) if p.is_file()})
    # This checks the committed independent source/matrix/ranking audit first.
    audit = gate.validated_audit(protocol)
    signal, rankings, symbols = forward.signal_inputs(protocol)
    calendar_extension(signal['benchmark_sessions'], sessions)
    roots = [public / 'observations', data / 'observations']
    if any(not (roots[0] / p.name / 'observation.json').exists()
           for root in roots for p in root.glob('*') if p.is_dir()):
        raise ValueError('Unfinished observation directory must be investigated')
    observations = []
    for path in sorted(roots[0].glob('*/observation.json')):
        if path.parent.name > sessions[-1]:
            continue
        record, sources = observation.validated_observation(path, protocol, profile, signal, symbols)
        calendar_extension(record['sessions'], sessions)
        observations.append((path, record, sources))
    observations.sort(key=lambda row: (stamp(row[1]['observed_at']), sha(row[0])))
    for left, right in zip(observations, observations[1:]):
        calendar_extension(left[1]['sessions'], right[1]['sessions'])
    selected = {}
    for horizon in settings['horizons']:
        vintage = first_mature_observation(observations, profile['day'], sessions, horizon)
        if vintage is not None:
            selected.setdefault(vintage[0], dict(vintage=vintage, horizons=[]))['horizons'].append(horizon)
    horizons = {}
    # Load each symbol's parquet once per selected vintage, shared across H1/H3/H5.
    for path, item in selected.items():
        _, vintage, sources = item['vintage']
        risks = risk_vintage(observations, vintage['observed_at'])
        targets = {h: {} for h in item['horizons']}
        for symbol in symbols:
            source = sources[symbol]
            bars = pd.read_parquet(ROOT / source['bars']) if source['ok'] else None
            risk = {day: states.get(symbol, 'UNKNOWN_NOT_IN_RETURNED_LIST') for day, states in risks.items()}
            for horizon in targets:
                targets[horizon][symbol] = quote_target(signal, vintage['sessions'], bars, vintage['observed_at'], horizon, risk)
        for horizon, values in targets.items():
            horizons[str(horizon)] = dict(observation=str(path.relative_to(ROOT)), observation_sha256=sha(path),
                observed_at=vintage['observed_at'], asof=vintage['day'],
                window=target_window(profile['day'], vintage['sessions'], horizon),
                metrics=forward.quote_metrics(rankings, values, settings['top_k']))
    return dict(protocol=protocol, status='AUDITED_SIGNAL', candidates=len(symbols),
        signal=profile['signal'], signal_sha256=sha(ROOT / profile['signal']),
        signal_audit_sha256=sha(public / 'signal_audit_v87.json'),
        audited_signal_evidence_files=len(audit['evidence_sha256']),
        selections={name: frame.symbol.head(settings['top_k']).tolist() for name, frame in rankings.items()},
        observations={str(p.relative_to(ROOT)): sha(p) for p, _, _ in observations}, horizons=horizons)


def describe(rows, observed_sessions, settings):
    mature = [r for r in rows if r['window']['status'] == 'QUOTE_WINDOW_OBSERVED']
    ready = [r for r in mature if r['status'] == 'PAIRED_QUOTES_READY_EXECUTION_UNRESOLVED']
    output = dict(scheduled_cohorts=len(rows), mature_scheduled_cohorts=len(mature), paired_ready_cohorts=len(ready),
        missing_or_unresolved_mature_cohorts=len(mature)-len(ready), observation_sessions_since_anchor=observed_sessions,
        complete_mature_stream=bool(mature) and len(ready) == len(mature), models={}, paired_differences={},
        uncertainty_status='WAIT_MATURE_COHORTS', p_value=None, confidence_interval=None,
        significance_claim=False, winner=None, model_promotion_allowed=False,
        qualified_win_rate=None, whole_history_net_metrics=None)
    for name in forward.MODELS:
        output['models'][name] = dict(mean_canonical_quote_return=None, mean_raw_quote_return=None,
            mean_positive_canonical_quote_fraction=None, cohort_mean_sample_std=None)
    for left, right in PAIRS:
        output['paired_differences'][left + '_minus_' + right] = dict(mean=None, sample_std=None,
            hac_main=None, hac_sensitivity={})
    if not mature:
        return output
    if len(ready) != len(mature):
        output['uncertainty_status'] = 'INCOMPLETE_SCHEDULED_STREAM_NO_POOLED_ESTIMATES'
        return output
    means = {}
    for name in forward.MODELS:
        values = np.asarray([r['metrics']['models'][name]['mean_canonical_quote_return'] for r in ready], dtype=float)
        means[name] = values
        output['models'][name] = dict(mean_canonical_quote_return=float(values.mean()),
            mean_raw_quote_return=float(np.mean([r['metrics']['models'][name]['mean_raw_quote_return'] for r in ready])),
            mean_positive_canonical_quote_fraction=float(np.mean([r['metrics']['models'][name]['positive_canonical_quote_fraction'] for r in ready])),
            cohort_mean_sample_std=float(values.std(ddof=1)) if len(values) > 1 else None)
    for left, right in PAIRS:
        difference = means[left] - means[right]
        item = output['paired_differences'][left + '_minus_' + right]
        item.update(mean=float(difference.mean()), sample_std=float(difference.std(ddof=1)) if len(difference) > 1 else None)
        if observed_sessions >= settings['minimum_observation_sessions'] and len(difference) >= 2:
            item['hac_main'] = hac_mean_se(difference)
            item['hac_sensitivity'] = {str(lag): hac_mean_se(difference, lag) if lag < len(difference) else None
                for lag in settings['sensitivity_lags_cohorts']}
    output['uncertainty_status'] = ('ASYMPTOTIC_SE_DIAGNOSTIC_ONLY_NO_TEST_OR_PROMOTION'
        if observed_sessions >= settings['minimum_observation_sessions'] and len(ready) >= 2
        else 'DESCRIPTIVE_ONLY_BELOW_REGISTERED_OBSERVATION_GATE')
    return output


def paired_ready(metrics, top_k):
    if not metrics or set(metrics['models']) != set(forward.MODELS):
        return False
    ready = metrics['paired_top_k_quotes_ready'] and all(
        item['selected_count'] == top_k and item['known_selected_targets'] == top_k for item in metrics['models'].values())
    if ready:
        for item in metrics['models'].values():
            values = [item[k] for k in ('mean_canonical_quote_return', 'mean_raw_quote_return', 'positive_canonical_quote_fraction')]
            if any(v is None or not np.isfinite(v) for v in values) or not 0 <= values[2] <= 1:
                raise ValueError('Invalid ready four-model quote metrics')
    return ready


def aggregate(sessions, cohorts, settings):
    days = scheduled_dates(sessions, settings)
    if any(day not in sessions or day < settings['anchor'] for day in cohorts):
        raise ValueError('Cohort outside prospective observed calendar')
    observed_sessions = len(sessions) - sessions.index(settings['anchor']) if days else 0
    by_horizon = {}
    for horizon in settings['horizons']:
        rows, previous = [], None
        for day in days:
            cohort = cohorts.get(day)
            window = target_window(day, sessions, horizon)
            selected = cohort.get('selections') if cohort else None
            vintage = cohort.get('horizons', {}).get(str(horizon)) if cohort else None
            metrics = vintage['metrics'] if vintage else None
            ready = paired_ready(metrics, settings['top_k'])
            if cohort is None:
                status = 'MISSING_REGISTERED_SIGNAL'
            elif cohort['status'] != 'AUDITED_SIGNAL':
                status = cohort['status']
            elif window['status'] != 'QUOTE_WINDOW_OBSERVED':
                status = 'WAIT_FUTURE_SESSIONS'
            elif vintage is None:
                status = 'MISSING_MATURE_OBSERVATION'
            else:
                if (vintage['window']['entry_date'] != window['entry_date'] or vintage['window']['exit_date'] != window['exit_date']
                    or vintage['asof'] > sessions[-1]):
                    raise ValueError('Selected vintage has a different quote window')
                status = 'PAIRED_QUOTES_READY_EXECUTION_UNRESOLVED' if ready else 'UNRESOLVED_PAIRED_QUOTES'
            turnover = {name: selection_turnover(previous.get(name) if previous else None,
                selected.get(name) if selected else None, settings['top_k']) for name in forward.MODELS}
            rows.append(dict(signal_date=day, window=window, status=status, metrics=metrics,
                selected_observation=vintage['observation'] if vintage else None,
                selection_turnover_from_previous_scheduled_cohort=turnover))
            previous = selected
        by_horizon[str(horizon)] = dict(cohorts=rows, statistics=describe(rows, observed_sessions, settings))
    return dict(status='QUOTE_DIAGNOSTICS_ONLY_EXECUTION_UNRESOLVED' if days else 'WAIT_PROSPECTIVE_ANCHOR',
        fixed_anchor=settings['anchor'], asof_session=sessions[-1], scheduled_dates=days,
        primary_horizon=5, secondary_horizons=[1, 3], by_horizon=by_horizon,
        secondary_signal_dates=sorted(set(cohorts)-set(days)),
        secondary_signal_dates_pooled=False, vintages_count_as_new_samples=False,
        qualified_win_rate=None, whole_history_net_metrics=None, winner=None,
        model_promoted=False, model_promotion_allowed=False, significance_claim=False)


def run(context_protocol):
    settings = load_settings()
    committed(ROOT / context_protocol)
    context = read(context_protocol)
    _, benchmark, audit = current_context(dict(day=context['day'], context_protocol=context_protocol))
    sessions = benchmark.date.tolist()
    scheduled_dates(sessions, settings)
    cohorts, inputs = {}, {context_protocol: sha(ROOT / context_protocol), PROTOCOL: sha(ROOT / PROTOCOL)}
    context_public = ROOT / context['report_directory']
    for path in [context_public / 'summary.json', context_public / 'context_audit.json', ROOT / audit['current_universe']]:
        inputs[str(path.relative_to(ROOT))] = sha(path)
    paths = sorted((ROOT / 'research/asr_daily_contracts').glob('*/four_model_forward_v86.json'))
    known_days = set()
    for path in paths:
        if path.parent.name > sessions[-1]:
            continue
        protocol = str(path.relative_to(ROOT))
        profile = read(protocol)
        if profile['day'] != path.parent.name or profile['day'] in cohorts:
            raise ValueError('Duplicate or mismatched cohort identity')
        cohorts[profile['day']] = verified_cohort(protocol, sessions, settings)
        known_days.add(profile['day'])
        inputs[protocol] = sha(path)
    # Do not silently omit an orphan successful/failed capture without its contract.
    for root in ['data_research/asr_v86/cohorts', 'reports_v3/asr_v86/cohorts']:
        for path in (ROOT / root).glob('*'):
            if path.is_dir() and path.name <= sessions[-1] and path.name not in known_days:
                raise ValueError('Cohort directory without a registered protocol')
    output = aggregate(sessions, cohorts, settings)
    output.update(phase='v90-preregistered-four-model-paired-quote-cohorts', generated_at=datetime.now(timezone.utc).isoformat(),
        inputs_sha256=inputs, cohort_evidence=cohorts, new_http_requests=0, new_training_runs=0, new_account_replays=0)
    key = hashlib.sha256(json.dumps(dict(inputs=inputs, cohorts=cohorts), sort_keys=True).encode()).hexdigest()
    public = ROOT / settings['report_directory'] / 'snapshots' / key
    public.mkdir(parents=True, exist_ok=False)
    write_json(public / 'summary.json', output)
    return public / 'summary.json'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--context-protocol', required=True)
    print(run(parser.parse_args().context_protocol).relative_to(ROOT))
