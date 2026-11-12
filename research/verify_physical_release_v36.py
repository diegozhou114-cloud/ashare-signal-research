"""Check committed v36 artifacts and synchronized publication without rerunning PnL."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FROZEN = 'fc4a577'
BASE = '7659910'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    files = subprocess.check_output(['git', 'diff', '--name-only', BASE, FROZEN], cwd=ROOT, text=True).splitlines()
    hashes = {}
    for name in files:
        path = ROOT/name
        assert path.read_bytes() == subprocess.check_output(['git', 'show', FROZEN+':'+name], cwd=ROOT), name
        hashes[name] = sha(path)
    prior = json.loads(subprocess.check_output(['git', 'show', BASE+':reports_v3/validation.json'], cwd=ROOT))
    current = json.loads((ROOT/'reports_v3/validation.json').read_text())
    for key, value in prior.items():
        if key != 'latest_research':
            assert current[key] == value, key
    assert current['prior_latest_research_before_v36'] == prior['latest_research']
    assert current['latest_research'] == 'asr_v36_primary_dates_common_replay'
    field = current['asr_v36_primary_dates_common_replay']
    assert field['qualified_win_rate'] is None and field['full_common_replay_complete'] is False
    assert field['status'] == 'PAPER_ONLY_BLOCKED' and not field['live_trading_approved']
    tests = json.loads((ROOT/'reports_v3/asr_v36/test_results.json').read_text())
    assert tests['tests'] == 85 and tests['status'] == 'PASS'
    assert tests['output_sha256'] == sha(ROOT/'reports_v3/asr_v36/required_tests.txt')
    verification = json.loads((ROOT/'reports_v3/asr_v36/verification.json').read_text())
    assert verification['status'] == 'PASS' and verification['known_daily_cash_and_nav_rows'] == 801
    assert verification['old_outputs_unchanged'] == 83 and verification['historical_weights_unchanged'] == 56
    assert verification['historical_dividend_claims_before_interruptions'] == 0
    causality = json.loads((ROOT/'reports_v3/asr_v36/execution_causality.json').read_text())
    assert causality['status'] == 'PASS' and len(causality['accounts']) == 12
    queue = json.loads((ROOT/'reports_v3/asr_v36/next_event_queue.json').read_text())
    assert {(e['symbol'], e['ex_date']) for e in queue['events']} == {
        ('sz002433', '2013-04-02'), ('sh600157', '2013-04-15'), ('sz002484', '2013-05-14'), ('sz002361', '2013-04-16')}
    assert sum(len(e['accounts']) for e in queue['events']) == 12
    for name in ['MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md']:
        first = (ROOT/name).read_text().split('## ')[1]
        assert 'v36' in first and 'PAPER_ONLY_BLOCKED' in first
    result = dict(status='PASS', frozen_results_commit=FROZEN, frozen_file_sha256=hashes,
        synchronized_state_files=4, prior_validation_fields_preserved=True,
        tests=85, independent_verification='PASS', execution_causality_accounts=12,
        next_event_queue=4, new_pnl_in_release_check=False, qualified_win_rate=None)
    with (ROOT/'reports_v3/asr_v36/release_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print('PASS: frozen files, four publication states and all12 account evidence synchronized')


if __name__ == '__main__':
    run()
