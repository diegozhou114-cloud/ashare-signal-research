"""Verify a committed v43 publication against its frozen audits and v42 record."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = 'f4e10c0'
PUB = ROOT/'reports_v3/asr_v43'
REPORT = 'docs/asr-v43-batch-dates-common-replay-2026-11-12.md'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def git_bytes(commit, name):
    return subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)


def run(frozen):
    frozen = subprocess.check_output(['git', 'rev-parse', frozen], cwd=ROOT, text=True).strip()
    names = subprocess.check_output(['git', 'diff', '--name-only', BASE, frozen], cwd=ROOT, text=True).splitlines()
    hashes = {}
    for name in names:
        assert (ROOT/name).read_bytes() == git_bytes(frozen, name), name
        hashes[name] = sha(ROOT/name)
    old = json.loads(git_bytes(BASE, 'reports_v3/validation.json'))
    new = saved('reports_v3/validation.json')
    for key, value in old.items():
        if key != 'latest_research':
            assert new[key] == value, key
    assert new['prior_latest_research_before_v43'] == old['latest_research']
    assert new['latest_research'] == 'asr_v43_batch_dates_common_replay'
    current = new[new['latest_research']]
    s = saved('reports_v3/asr_v43/summary.json')
    assert current['status'] == s['status'] == 'PAPER_ONLY_BLOCKED'
    for key in ('qualified_win_rate', 'whole_history_net_metrics'):
        assert current[key] is s[key] is None
    for key in ('model_retrained', 'parameter_search', 'strict_pit_qualified', 'live_trading_approved'):
        assert current[key] is s[key] is False
    assert not current['full_common_replay_complete']
    assert current['implementation_commit'] == '07a33ec'
    assert s['registration_commit'] == current['registration_commit'] == '2b90695'
    assert s['source_review_commit'] == s['replay_plan_commit'] == current['source_review_and_plan_commit'] == '9bf7dd7'
    for commit, name in [('2b90695', 'research/asr_v43_primary_batch.json'),
                         ('9bf7dd7', 'research/asr_v43_replay_plan.json'),
                         ('9bf7dd7', 'reports_v3/asr_v43/source_review.json'),
                         ('07a33ec', 'run_asr_physical_v43.py')]:
        assert git_bytes(commit, name) == (ROOT/name).read_bytes(), name
        subprocess.run(['git', 'merge-base', '--is-ancestor', commit, frozen], cwd=ROOT, check=True)
    plan = saved('research/asr_v43_replay_plan.json')
    for group in (s['implementation_sha256'], s['output_sha256'], plan['input_sha256']):
        for name, value in group.items():
            assert sha(ROOT/name) == value, name
    assert s['unchanged_executor'] and s['primary_record_dates_added'] == current['primary_dates_added'] == 28
    assert (s['pure_cash_adapter_events'], s['mixed_adapter_events']) == (74, 2)
    assert s['full_old_12_account_parity'] and s['old_known_prefix_preserved'] and s['full_candidate_choices_preserved']
    accounts = s['accounts']
    assert len(accounts) == 12 and all(a['qualified_win_rate'] is None for a in accounts)
    days = {'asr': 89, 'ridge': 85, 'tsp_reversal_adapted': 97, 'tsp_volume_adapted': 87}
    assert current['known_days_per_strategy'] == days
    assert all(a['known_calendar_rows'] == days[a['strategy']] for a in accounts)
    assert s['capital_cny'] == plan['capital_cny'] == 200000
    assert s['short_term_cap_fraction'] == plan['short_term_cap_fraction'] == 1

    audit = saved('reports_v3/asr_v43/verification.json')
    assert audit['status'] == 'PASS'
    assert audit['totals'] == dict(known_days=1074, fills=5624, candidates=126639, claims=19,
        paid_claims=19, mixed_credits=6, tax_disposals=15, tax_debits=15, tax_paid_cny='624.00')
    assert current['known_account_days'] == audit['totals']['known_days']
    assert current['fills'] == audit['totals']['fills']
    assert current['historical_paid_claims'] == 19 and current['historical_unpaid_claims'] == 0
    assert current['historical_simulated_tax_debited_cny'] == audit['totals']['tax_paid_cny']
    assert current['full_calendar_rows'] == audit['full_calendar_rows'] == 40200
    assert current['full_candidates'] == audit['totals']['candidates']
    assert audit['old_outputs_unchanged'] == 83 and audit['historical_weights_unchanged'] == 56
    assert audit['bundle_unchanged'] and not audit['actual_broker_tax_debit_verified']
    tests = saved('reports_v3/asr_v43/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == current['tests'] == 97
    assert tests['output_sha256'] == sha(PUB/'required_tests.txt')
    parity = saved('reports_v3/asr_v43/old_executor_parity.json')
    assert parity['status'] == 'PASS' and len(parity['accounts']) == 12
    causal = saved('reports_v3/asr_v43/execution_causality.json')
    assert causal['status'] == 'PASS' and len(causal['accounts']) == 12
    assert causal['cutoff'] == plan['future_perturbation_cutoff'] == current['future_perturbation_cutoff'] == '2013-06-21'
    source = saved('reports_v3/asr_v43/source_verification.json')
    assert source['status'] == 'PASS_SOURCE_PROVENANCE_ONLY'
    for key, state_key, expected in [('documents', 'reviewed_documents', 35),
            ('pdf_pages_reextracted', 'reviewed_pages', 102), ('exact_term_quotes', 'exact_term_quotes', 239),
            ('all_exact_quotes', 'all_source_quotes', 376), ('unknown_fields_preserved', 'unknown_source_fields', 182)]:
        assert source[key] == current[state_key] == expected
    assert source['source_review_sha256'] == sha(PUB/'source_review.json') == s['source_review_sha256']
    assert source['visual_manifest_sha256'] == sha(PUB/'visual_manifest.json')
    exposures = pd.read_csv(PUB/'reviewed_event_exposures.csv', dtype=str).fillna('')
    assert len(exposures) == current['reviewed_account_events'] == 336
    assert exposures.claim_state.value_counts().to_dict() == dict(NO_ENTITLEMENT_ZERO_RECORD_HOLDING=240, ACCOUNT_UNRESOLVED=96)
    assert exposures.loc[exposures.claim_state.eq('ACCOUNT_UNRESOLVED'), 'physical_qty'].eq('').all()

    life = pd.read_csv(PUB/'historical_claim_lifecycle.csv', dtype=str).fillna('')
    prior = pd.read_csv(ROOT/'reports_v3/asr_v42/historical_claim_lifecycle.csv', dtype=str).fillna('')
    key = ['account', 'event_id', 'tax_lot_id']
    static = key + ['symbol', 'record_date', 'ex_date', 'pay_date', 'original_qty',
        'recorded_bonus_qty', 'recorded_transfer_qty', 'cash_initial_net_cny', 'batch_id', 'tax_acquired']
    pd.testing.assert_frame_equal(life[static], prior[static], check_exact=True)
    unchanged = ~life.symbol.eq('sz000852')
    pd.testing.assert_frame_equal(life.loc[unchanged], prior.loc[unchanged], check_exact=True)
    assert len(life) == 19 and life.cash_paid.eq('True').all()
    petro = life[~unchanged]
    assert petro.net_pnl_cny.tolist() == ['216.29', '206.65', '187.39']
    assert petro.cash_credit_dates.eq('2013-05-17').all()
    assert petro.tax_debited_cny.eq('18.00').all() and petro.simulated_tax_debit_dates.eq('2013-05-20').all()
    transitions = saved('reports_v3/asr_v43/claim_transitions.json')
    assert transitions['status'] == 'PASS' and len(transitions['transitions']) == current['changed_prior_claims'] == 3
    assert transitions['static_entitlements_preserved'] and current['prior19_claim_identities_preserved']
    assert transitions['prior_journal_and_disposal_prefixes_preserved'] and current['prior_journal_prefixes_preserved']
    for a in accounts:
        name = a['account']+'__ledger.json'
        before = saved('data_research/asr_v42/'+name)
        after = saved('data_research/asr_v43/'+name)
        for field in ('journal', 'tax_disposals'):
            assert after[field][:len(before[field])] == before[field], (name, field)
    asr = life[life.account.str.startswith('asr')]
    assert len(asr) == current['asr_tax_claims_still_unresolved'] == 4
    assert asr.net_pnl_cny.eq('').all() and asr.original_entitlement_qty_remaining.map(int).sum() == 1300
    netting = saved('reports_v3/asr_v43/retained_asr_netting_path.json')
    assert netting['status'] == 'PASS' and netting['previous_claim_identities_preserved'] == 19
    assert [a['pending_tax_reserve_cny'] for a in netting['accounts']] == ['7.00', '4.00', '4.00']
    assert all(a['current_as_of'] == '2013-05-22' and a['net_pnl_cny'] is None for a in netting['accounts'])

    spec = saved('research/asr_v44_primary_batch.json')
    batch = saved('reports_v3/asr_v43/batch_selection_verification.json')
    expected = {(a['first_interruption']['symbol'], a['first_interruption']['ex_date']) for a in accounts}
    assert {(e['symbol'], e['ex_date']) for e in spec['events'] if e['discovery_role'] == 'FIRST_INTERRUPTION'} == expected
    assert len(spec['events']) == current['next_event_count'] == 28
    assert batch['status'] == 'PASS' and batch['eligible_extra_events'] == current['next_eligible_chronological_source_events'] == 195
    assert batch['selected_extra_events'] == 24 and batch['mandatory_first_events'] == 4
    assert batch['new_source_requests'] == 0 and not batch['new_pnl_read_for_selection']
    assert batch['registration_sha256'] == sha(ROOT/'research/asr_v44_primary_batch.json')
    for name, value in spec['input_sha256'].items():
        assert sha(ROOT/name) == value, name
    links_checked = 0
    for name in ('MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md', 'README.md', REPORT):
        content = (ROOT/name).read_text()
        if name == 'README.md':
            part = content.split('## ')[0]
            assert 'asr v43' in part and 'PAPER_ONLY_BLOCKED' in part
        elif name == REPORT:
            part = content
        else:
            part = content.split('## ')[1]
            assert all(word in part for word in ('v43', 'PAPER_ONLY_BLOCKED', '07a33ec', '1,074'))
        for target in re.findall(r'\]\(([^)]+)\)', part):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(), (name, target)
                links_checked += 1
    result = dict(status='PASS', frozen_results_commit=frozen, frozen_file_sha256=hashes,
        synchronized_state_files=4, readme_current=True, prior_validation_fields_preserved=True,
        publication_local_links_checked=links_checked, tests=97, independent_verification='PASS',
        execution_causality_accounts=12, source_review_documents=35, source_review_pages=102,
        known_account_days=1074, fills=5624, historical_claims=19, historical_paid_claims=19,
        prior19_claim_identities_preserved=True, prior_journal_prefixes_preserved=True, changed_prior_claims=3,
        next_mandatory_events=4, next_registered_events=28, actual_broker_tax_debit_verified=False,
        new_pnl_in_release_check=False, qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('PASS: committed v43 publication, preserved claim identities, settlement changes and next28-event registration agree')


if __name__ == '__main__':
    run(sys.argv[1])
