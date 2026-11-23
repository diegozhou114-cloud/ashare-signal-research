"""Offline sensitivity of sealed quote comparisons to unresolved cohorts; no fills."""
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v77_missing_cohort_scope.json'


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run():
    spec = json.loads((ROOT / SPEC).read_bytes())
    for path, value in {**spec['input_sha256'], **spec['implementation_sha256']}.items():
        assert digest(path) == value, path
    registration = subprocess.check_output(
        ['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT).decode().strip()
    for path in [SPEC, *spec['implementation_sha256']]:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    with (ROOT / spec['cohort_file']).open(newline='') as handle:
        rows = list(csv.DictReader(handle))
    assert rows and [r['date'] for r in rows] == sorted({r['date'] for r in rows})
    ledger = []
    for row in rows:
        assert row['mature'] in ['True', 'False']
        ready = row['status'] == 'ALL_THREE_TOP_K_QUOTES_READY'
        assert (row['mature'], row['status']) in [
            ('True', 'ALL_THREE_TOP_K_QUOTES_READY'), ('True', 'UNRESOLVED'), ('False', 'WAIT_HORIZON')]
        values = {}
        for model in spec['models']:
            assert int(row[model + '__selected_count']) == 20
            count = int(row[model + '__selected_quote_targets_ready'])
            assert 0 <= count <= 20
            text = row[model + '__top_k_mean_hfq_quote_return']
            assert bool(text) == ready
            if ready:
                assert count == 20
                values[model] = Decimal(text)
                assert values[model].is_finite()
        for pair in spec['pairs']:
            if ready:
                a, b = values[pair['left']], values[pair['right']]
                state = 'higher' if a > b else 'lower' if a < b else 'tie'
            else:
                state = 'unresolved' if row['mature'] == 'True' else 'immature'
            ledger.append(dict(date=row['date'], year=row['date'][:4], pair=pair['id'], state=state))
    results = []
    for period in ['ALL', *sorted({r['year'] for r in ledger})]:
        for pair in spec['pairs']:
            selected = [r for r in ledger if r['pair'] == pair['id'] and (period == 'ALL' or r['year'] == period)]
            counts = {key:sum(r['state'] == key for r in selected)
                      for key in ['higher', 'lower', 'tie', 'unresolved', 'immature']}
            known = counts['higher'] + counts['lower'] + counts['tie']
            mature = known + counts['unresolved']
            assert mature > 0
            low, high = counts['higher'], counts['higher'] + counts['unresolved']
            results.append(dict(period=period, pair=pair['id'], mature=mature, common_ready=known, **counts,
                lower_numerator=low, upper_numerator=high, denominator=mature,
                lower_fraction=f'{low}/{mature}', upper_fraction=f'{high}/{mature}',
                lower_pct=100 * low / mature, upper_pct=100 * high / mature,
                majority_sensitivity='LOWER_ABOVE_HALF' if 2 * low > mature else
                    'UPPER_AT_MOST_HALF' if 2 * high <= mature else 'STRADDLES_HALF',
                additional_higher_needed_for_strict_majority=max(0, mature // 2 + 1 - low)))
    output = ROOT / spec['output_dir']
    output.mkdir(exist_ok=True)
    hashes = {}
    for name, content in [('cohort_comparisons.csv', ledger), ('comparison_bounds.csv', results)]:
        buffer = io.StringIO(newline='')
        writer = csv.DictWriter(buffer, fieldnames=list(content[0]))
        writer.writeheader()
        writer.writerows(content)
        path = output / name
        with path.open('x', newline='') as handle:
            handle.write(buffer.getvalue())
        hashes[str(path.relative_to(ROOT))] = digest(str(path.relative_to(ROOT)))
    summary = dict(phase='v77-sealed-cohort-quote-comparison-sensitivity', generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=registration, protocol_sha256=digest(SPEC), input_sha256=spec['input_sha256'],
        implementation_sha256=spec['implementation_sha256'], output_sha256=hashes,
        scheduled_cohorts=len(rows), comparisons=len(ledger), all_period=[r for r in results if r['period'] == 'ALL'],
        interpretation=spec['interpretation'], is_blind_experiment=False, model_promoted=False,
        statistical_significance_claim=False, unknown_outcomes_imputed=False,
        new_http_requests=0, new_market_requests=0, new_training_runs=0, new_account_replays=0,
        new_fills=0, old_tests_rerun=0, old_auditors_rerun=0,
        qualified_win_rate=None, whole_history_net_metrics=None, status='PAPER_ONLY_BLOCKED')
    with (output / 'summary.json').open('x') as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
