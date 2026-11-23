"""Verify committed source-only publication, history preservation and honest scope."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v52'
REPORT = 'docs/asr-v52-revised-annual-lead-closure-2026-11-13.md'


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run(commit):
    contract = saved('reports_v3/asr_v52/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT), name
    for name, digest in contract['frozen_sha256'].items():
        assert sha(ROOT/name) == digest, name
    summary = saved('reports_v3/asr_v52/summary.json')
    assert summary['status'] == 'PAPER_ONLY_BLOCKED' and summary['source_review_commit'] == '59b8a3a'
    assert summary['last_verified_replay'] == 'asr_v50' and summary['last_verified_accounts'] == 18
    prior = saved('reports_v3/asr_v50/summary.json')
    groups = saved('reports_v3/asr_v50/verification.json')['groups']
    assert summary['last_verified_groups'] == groups
    assert summary['last_verified_account_progress'] == [dict(account=a['account'], known_calendar_rows=a['known_calendar_rows'], first_interruption=a['first_interruption']) for a in prior['accounts']]
    for name, digest in summary['input_sha256'].items():
        assert sha(ROOT/name) == digest, name
    for key in ['qualified_win_rate', 'whole_history_net_metrics', 'probabilities', 'weighted_result', 'global_return_bounds']:
        assert summary[key] is None
    for key in ['new_market_replay', 'model_retrained', 'parameter_search', 'actual_broker_reconciled', 'strict_pit_qualified', 'old_outputs_modified']:
        assert summary[key] is False
    assert summary['primary_dates_added'] == summary['new_settlement_events'] == 0
    assert summary['new_http_requests'] == summary['new_pdf_responses'] == 2
    source = saved('reports_v3/asr_v52/source_verification.json')
    assert source['status'] == 'PASS_REVISED_SOURCE_CONFLICT_PRESERVED'
    assert (source['full_pdf_pages_machine_reextracted'], source['selected_text_and_visual_pages'], source['other_pages_not_human_reviewed'], source['exact_citations']) == (147, 66, 81, 80)
    assert source['public_revised_annual_lead_closed'] and source['prior_unretrieved_revisions_remaining'] == 2
    preserved = saved('reports_v3/asr_v52/preservation_verification.json')
    assert preserved['status'] == 'PASS' and preserved['checked_file_count'] == 1251
    assert preserved['old_outputs_unchanged'] == 83 and preserved['historical_weights_unchanged'] == 56 and preserved['bundle_unchanged']
    for name, digest in preserved['checked_sha256'].items():
        assert sha(ROOT/name) == digest, name
    tests = saved('reports_v3/asr_v52/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == 162 and tests['output_sha256'] == sha(PUB/'test_log.txt')
    for name in ['MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md']:
        before = subprocess.check_output(['git', 'show', '59b8a3a:'+name], cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n', 1)[1]), name
    before = subprocess.check_output(['git', 'show', '59b8a3a:README.md'], cwd=ROOT).decode()
    assert (ROOT/'README.md').read_text().endswith(before[before.index('## 历史v10'):])
    old = json.loads(subprocess.check_output(['git', 'show', '59b8a3a:reports_v3/validation.json'], cwd=ROOT))
    new = saved('reports_v3/validation.json')
    assert all(new[k] == v for k, v in old.items() if k != 'latest_research')
    assert new['prior_latest_research_before_v52'] == old['latest_research']
    assert new['latest_research'] == 'asr_v52_revised_annual_lead_closure' and new[new['latest_research']] == summary
    next_step = saved('research/asr_v53_next_step_protocol.json')
    assert next_step['public_revised_annual_lead_closed'] and next_step['registered_only']
    assert not any(next_step[k] for k in ['new_source_collected', 'new_replay_run', 'model_retrained'])
    for name, digest in next_step['input_sha256'].items():
        assert sha(ROOT/name) == digest, name
    links = 0
    for name in [REPORT, 'README.md', 'MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md']:
        raw = (ROOT/name).read_text()
        current = raw if name == REPORT else raw[:raw.index('## 历史v10')] if name == 'README.md' else raw.split('## ')[1]
        assert 'v52' in current and 'PAPER_ONLY_BLOCKED' in current
        for target in re.findall(r'\]\(([^)]+)\)', current):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(), (name, target)
                links += 1
    for revision in ['12196ac', 'b1e0667', '59b8a3a']:
        subprocess.run(['git', 'merge-base', '--is-ancestor', revision, commit], cwd=ROOT, check=True)
    result = dict(status='PASS', publication_commit=commit,
        frozen_file_sha256={n: sha(ROOT/n) for n in contract['publication_files']},
        new_market_replay=False, machine_reextracted_pages=147, selected_reviewed_pages=66,
        exact_citations=80, tests=162, prior_accounts_preserved=18, local_links_checked=links,
        next_step_registered_only=True, qualified_win_rate=None, whole_history_net_metrics=None)
    with (PUB/'release_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('PASS v52 publication; revised-annual lead closed, historical accounts preserved, performance remains unqualified')


if __name__ == '__main__':
    run(sys.argv[1])
