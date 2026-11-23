"""Separate prospective three-model branch, consuming verified v56 quote evidence."""
import argparse
from datetime import date, datetime, time, timezone
import hashlib
import json

import joblib
import numpy as np
import pandas as pd

import asr_ranker_candidate_v58 as candidate
import asr_comparison_v56 as base
from asr_cohort_statistics_v57 import verify_snapshot
from asr_forward_v53 import LOCAL, current_session, score_same_input

ROOT = candidate.ROOT
SPEC = 'research/asr_v58_ranker_comparison.json'
PUB = 'reports_v3/asr_v58/comparison'


def load_spec():
    candidate.committed(SPEC)
    spec = json.loads((ROOT/SPEC).read_text())
    for name, digest in spec['frozen_sha256'].items():
        if candidate.sha(ROOT/name) != digest:
            raise ValueError('Changed comparison input: '+name)
        if not name.startswith('data_research/'):
            candidate.committed(name)
    training_spec, _ = candidate.load_spec()
    original_spec, _ = base.load_spec()
    return spec, training_spec, original_spec


def register(base_signal):
    spec, training_spec, original_spec = load_spec()
    candidate.committed(base_signal)
    original = json.loads((ROOT/base_signal).read_text())
    day = original['signal_date']
    current_session(day, datetime.now(timezone.utc))
    if base_signal not in original_spec['legacy_signal_records']:
        expected = 'reports_v3/asr_comparison_v56/signals/'+day+'__'+original['scope']+'/record.json'
        if base_signal != expected or original['comparison_spec_sha256'] != candidate.sha(base.SPEC):
            raise ValueError('Unregistered original signal')
    elif candidate.sha(ROOT/base_signal) != original_spec['legacy_signal_records'][base_signal]:
        raise ValueError('Changed legacy signal')
    if original['scope'] not in ['diagnostic_subset', 'primary_source_complete']:
        raise ValueError('Unregistered source scope')
    if original['model_sha256'] != original_spec['model_sha256']:
        raise ValueError('Different original weights')
    common = original['common_input']
    matrix = pd.read_parquet(base.checked(common['file'], common['sha256']))
    columns = training_spec['features']
    if len(matrix) != original['candidates'] or any(matrix[c].dtype != np.dtype('float32') for c in columns):
        raise ValueError('Different feature denominator or precision')
    models = {name: joblib.load(ROOT/path) for name, path in training_spec['models'].items()}
    models['asr_ranker_v58'] = joblib.load(ROOT/spec['candidate_model'])
    if any(b['features'] != columns for b in models.values()):
        raise ValueError('Different feature schemas')
    rankings = score_same_input(matrix, models)
    old = {}
    for name, row in original['rankings'].items():
        candidate.committed(row['file'])
        old[name] = pd.read_csv(base.checked(row['file'], row['sha256']))
        if old[name].symbol.tolist() != rankings[name].symbol.tolist():
            raise ValueError('Original ranking not reproduced')
        np.testing.assert_allclose(old[name].score, rankings[name].score, rtol=1e-12, atol=1e-14)
    symbols = base.pair_symbols(old, day)
    if sorted(matrix.symbol) != symbols or not matrix.date.eq(day).all():
        raise ValueError('Different candidate identities/date')
    now = datetime.now(timezone.utc)
    current_session(day, now)
    directory = ROOT/PUB/'signals'/(day+'__'+original['scope'])
    directory.mkdir(parents=True, exist_ok=False)
    record = dict(signal_date=day, scope=original['scope'], registered_at=now.isoformat(),
        source_generated_at=now.isoformat(), original_source_generated_at=original['source_generated_at'],
        base_signal_file=base_signal, base_signal_sha256=candidate.sha(ROOT/base_signal),
        comparison_spec_sha256=candidate.sha(ROOT/SPEC), common_input=common, candidates=len(symbols),
        counts_as_primary_complete_cohort=original['scope']=='primary_source_complete',
        original_requested=original['original_requested'], original_source_failed=original['original_source_failed'],
        qualified_win_rate=None, whole_history_net_metrics=None, rankings={})
    for name, frame in rankings.items():
        path = directory/(name+'_ranking.csv');frame.to_csv(path, index=False)
        record['rankings'][name] = dict(file=str(path.relative_to(ROOT)), sha256=candidate.sha(path))
    candidate.write_new(directory/'record.json', record)
    return record


def three_way_metrics(rankings, targets, top_k):
    if set(rankings) != {'asr', 'ridge', 'asr_ranker_v58'}:
        raise ValueError('All three models required')
    result = base.quote_metrics(rankings, targets, top_k)
    candidate_mean = result['models']['asr_ranker_v58']['top_k_mean_hfq_quote_return']
    for name in ['asr', 'ridge']:
        other = result['models'][name]['top_k_mean_hfq_quote_return']
        result['candidate_minus_'+name+'_mean_hfq_quote_return'] = None if candidate_mean is None else candidate_mean-other
    return result


def evaluate(evaluation_file):
    spec, training_spec, original_spec = load_spec()
    snapshot = verify_snapshot(ROOT/evaluation_file, original_spec)
    directories = sorted(p for p in (ROOT/PUB/'signals').glob('*') if p.is_dir())
    if not directories or any(not (p/'record.json').exists() for p in directories):
        raise ValueError('Missing or unfinished candidate registration')
    record_hashes = {str((p/'record.json').relative_to(ROOT)): candidate.sha(p/'record.json') for p in directories}
    key = hashlib.sha256(json.dumps(dict(records=record_hashes, evaluation=candidate.sha(ROOT/evaluation_file),
        spec=candidate.sha(ROOT/SPEC)), sort_keys=True).encode()).hexdigest()
    directory = ROOT/PUB/'evaluations'/key
    if directory.exists():
        raise FileExistsError('Identical comparison inputs already evaluated')
    rows = []
    for name in record_hashes:
        candidate.committed(name)
        record = json.loads((ROOT/name).read_text())
        if record['comparison_spec_sha256'] != candidate.sha(ROOT/SPEC):
            raise ValueError('Different candidate comparison rules')
        identity = (record['signal_date'], record['scope'])
        original = snapshot['records'].get(identity)
        if original is None:
            raise ValueError('Original evaluation does not cover registered candidate signal')
        base.checked(record['base_signal_file'], record['base_signal_sha256'])
        if original != json.loads((ROOT/record['base_signal_file']).read_text()) or record['common_input'] != original['common_input']:
            raise ValueError('Candidate and original signal inputs differ')
        window = base.horizon(record['signal_date'], snapshot['sessions'])
        if window['entry_date'] is not None:
            entry = datetime.combine(date.fromisoformat(window['entry_date']), time(9,30), tzinfo=LOCAL)
            if base.timestamp(record['registered_at']) >= entry or base.timestamp(record['source_generated_at']) >= entry:
                raise ValueError('Candidate registered after entry opening')
        rankings = {}
        symbols = set(snapshot['targets'][identity])
        matrix = pd.read_parquet(base.checked(record['common_input']['file'], record['common_input']['sha256']))
        bundles = {model: joblib.load(ROOT/path) for model, path in training_spec['models'].items()}
        bundles['asr_ranker_v58'] = joblib.load(ROOT/spec['candidate_model'])
        expected_scores = score_same_input(matrix, bundles)
        for model, row in record['rankings'].items():
            candidate.committed(row['file'])
            frame = pd.read_csv(base.checked(row['file'], row['sha256']))
            if len(frame) != len(symbols) or set(frame.symbol) != symbols or not frame.date.eq(record['signal_date']).all():
                raise ValueError('Different comparison candidates/date')
            if not np.isfinite(frame.score).all() or frame.symbol.tolist() != frame.sort_values(['score','symbol'], ascending=[False,True]).symbol.tolist():
                raise ValueError('Changed ranking order or scores')
            if model not in expected_scores or frame.symbol.tolist() != expected_scores[model].symbol.tolist():
                raise ValueError('Ranking no longer matches frozen weights')
            np.testing.assert_allclose(frame.score, expected_scores[model].score, rtol=1e-12, atol=1e-14)
            rankings[model] = frame
        rows.append(dict(signal_date=record['signal_date'], scope=record['scope'], **window,
            quoted_targets_ready=sum(t['hfq_open_return_5'] is not None for t in snapshot['targets'][identity].values()),
            quote_prediction_diagnostics=three_way_metrics(rankings, snapshot['targets'][identity], spec['top_k'])))
    directory.mkdir(parents=True, exist_ok=False)
    result = dict(generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED',
        comparison_spec_sha256=candidate.sha(ROOT/SPEC), base_evaluation=evaluation_file,
        base_evaluation_sha256=candidate.sha(ROOT/evaluation_file), signal_record_sha256=record_hashes,
        observed_at=snapshot['observed_at'], asof_session=snapshot['asof_session'], signals=rows,
        pooled_estimates_computed=False, model_promoted=False, significance_claim=False,
        qualified_win_rate=None, whole_history_net_metrics=None)
    candidate.write_new(directory/'evaluation.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['register', 'evaluate'])
    parser.add_argument('input', help='Committed v56/v55 signal record, or committed v56 evaluation')
    args = parser.parse_args()
    result = register(args.input) if args.command == 'register' else evaluate(args.input)
    print(json.dumps(result, ensure_ascii=False, indent=2))
