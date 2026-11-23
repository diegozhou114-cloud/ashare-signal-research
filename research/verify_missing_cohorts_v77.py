"""Independent integer/Fraction audit of v77; never imports its publisher."""
import csv
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def load(path):
    return json.loads((ROOT / path).read_bytes())


def table(path):
    with (ROOT / path).open(newline='') as handle:
        return list(csv.DictReader(handle))


def run():
    protocol = 'research/asr_v77_missing_cohort_scope.json'
    spec = load(protocol)
    summary_path = spec['output_dir'] + '/summary.json'
    summary = load(summary_path)
    registration = summary['registration_commit']
    for path in [protocol, *spec['implementation_sha256']]:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    for path, value in {**spec['input_sha256'], **spec['implementation_sha256'], **summary['output_sha256']}.items():
        assert sha(path) == value, path
    assert summary['protocol_sha256'] == sha(protocol)
    assert summary['input_sha256'] == spec['input_sha256']
    assert summary['implementation_sha256'] == spec['implementation_sha256']
    assert summary['interpretation'] == spec['interpretation']
    rows = table(spec['cohort_file'])
    assert len(rows) == len({r['date'] for r in rows}) == 670
    ledger = table(spec['output_dir'] + '/cohort_comparisons.csv')
    assert len(ledger) == len(rows) * len(spec['pairs']) == summary['comparisons']
    mature = [r for r in rows if r['mature'] == 'True']
    assert len(mature) == 669
    expected, mean_field = [], '__top_k_mean_hfq_quote_return'
    delta_fields = ['candidate_minus_asr_mean_hfq_quote_return', 'candidate_minus_ridge_mean_hfq_quote_return']
    for row in rows:
        ready = row['status'] == 'ALL_THREE_TOP_K_QUOTES_READY'
        if ready:
            means = {m:float(row[m + mean_field]) for m in spec['models']}
            assert all(math.isfinite(x) for x in means.values())
            for base, field in zip(['asr', 'ridge'], delta_fields):
                assert math.isclose(means['asr_ranker_v58'] - means[base], float(row[field]), rel_tol=1e-12, abs_tol=1e-14)
                assert (means['asr_ranker_v58'] > means[base]) == (float(row[field]) > 0)
        else:
            assert all(row[m + mean_field] == '' for m in spec['models'])
            assert all(row[f] == '' for f in delta_fields)
        for pair in spec['pairs']:
            if not ready:
                state = 'unresolved' if row['mature'] == 'True' else 'immature'
            else:
                left, right = Fraction(row[pair['left'] + mean_field]), Fraction(row[pair['right'] + mean_field])
                state = 'higher' if left > right else 'lower' if left < right else 'tie'
            expected.append(dict(date=row['date'], year=row['date'][:4], pair=pair['id'], state=state))
    assert ledger == expected
    bounds = table(spec['output_dir'] + '/comparison_bounds.csv')
    periods = ['ALL', *sorted({r['date'][:4] for r in rows})]
    assert [(r['period'], r['pair']) for r in bounds] == [(p, pair['id']) for p in periods for pair in spec['pairs']]
    for result in bounds:
        selected = [r for r in expected if r['pair'] == result['pair'] and (result['period'] == 'ALL' or r['year'] == result['period'])]
        counts = {state:len([r for r in selected if r['state'] == state])
                  for state in ['higher', 'lower', 'tie', 'unresolved', 'immature']}
        known = counts['higher'] + counts['lower'] + counts['tie']
        n = known + counts['unresolved']
        for k, v in dict(counts, common_ready=known, mature=n, denominator=n,
                         lower_numerator=counts['higher'], upper_numerator=counts['higher'] + counts['unresolved']).items():
            assert int(result[k]) == v, (result['period'], result['pair'], k)
        for side in ['lower', 'upper']:
            numerator = int(result[side + '_numerator'])
            assert result[side + '_fraction'] == f'{numerator}/{n}'
            assert math.isclose(float(result[side + '_pct']), float(100 * Fraction(numerator, n)), abs_tol=1e-12)
        lo, hi = Fraction(result['lower_fraction']), Fraction(result['upper_fraction'])
        expected_label = 'LOWER_ABOVE_HALF' if lo > Fraction(1, 2) else 'UPPER_AT_MOST_HALF' if hi <= Fraction(1, 2) else 'STRADDLES_HALF'
        assert result['majority_sensitivity'] == expected_label
        assert int(result['additional_higher_needed_for_strict_majority']) == max(0, n // 2 + 1 - counts['higher'])
    all_period = [r for r in bounds if r['period'] == 'ALL']
    for serialized, csv_row in zip(summary['all_period'], all_period):
        assert {k:str(v) for k,v in serialized.items()} == csv_row
    assert len(summary['all_period']) == 3 and summary['scheduled_cohorts'] == len(rows)
    previous = load('reports_v3/asr_v59/summary.json')
    for i, field in enumerate(['candidate_quote_mean_higher_than_asr_count', 'candidate_quote_mean_higher_than_ridge_count']):
        assert int(all_period[i]['higher']) == previous[field]
    for row in table('reports_v3/asr_v59/annual_coverage_and_conditional_counts.csv'):
        pair_rows = [r for r in bounds if r['period'] == row['year']]
        for r in pair_rows:
            for old, new in [('mature','mature'), ('common_ready','common_ready'), ('unresolved','unresolved')]:
                assert r[new] == row[old]
        assert pair_rows[0]['higher'] == row['candidate_higher_than_asr']
        assert pair_rows[1]['higher'] == row['candidate_higher_than_ridge']
    cases = 0
    for missing in range(7):
        # Exercise every binary completion of synthetic missing statuses, never real outcomes.
        values = [Fraction(1 + sum(x), 2 + missing) for x in product([0, 1], repeat=missing)]
        assert min(values) == Fraction(1, 2 + missing)
        assert max(values) == Fraction(1 + missing, 2 + missing)
        cases += len(values)
    protected = load(spec['continuation_file'])
    for path, value in protected['protected_code_sha256'].items():
        assert sha(path) == value
    assert sha('research/macos_sim_probe.swift') == protected['unrelated_swift_sha256']
    for base in [spec['preserve_base_commit'], spec['preserve_previous_head']]:
        diff = subprocess.check_output(['git', 'diff', '--name-status', base], cwd=ROOT).decode().splitlines()
        assert all(line.startswith('A\t') for line in diff)
    for field in ['new_http_requests','new_market_requests','new_training_runs','new_account_replays','new_fills','old_tests_rerun','old_auditors_rerun']:
        assert summary[field] == 0
    for field in ['is_blind_experiment','model_promoted','statistical_significance_claim','unknown_outcomes_imputed']:
        assert summary[field] is False
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['status'] == 'PAPER_ONLY_BLOCKED'
    receipt = dict(status='PASS', audited_at=datetime.now(timezone.utc).isoformat(),
        input_cohorts=670, mature_cohorts=669, comparison_rows_checked=len(ledger), bounds_rows_checked=len(bounds),
        synthetic_binary_completions_checked=cases, prior_annual_counts_reconciled=True,
        float_and_exact_decimal_ordering_agree=True, protected_files=len(protected['protected_code_sha256']),
        unknown_outcomes_imputed=False, summary_sha256=sha(summary_path), verifier_sha256=sha('research/verify_missing_cohorts_v77.py'),
        new_http_requests=0, new_market_requests=0, new_training_runs=0, new_fills=0, new_account_replays=0,
        old_tests_rerun=0, old_auditors_rerun=0, qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT / spec['output_dir'] / 'verification.json').open('x') as handle:
        json.dump(receipt, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
