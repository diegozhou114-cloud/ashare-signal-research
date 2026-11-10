"""Reconstruct coverage membership from raw account windows, independently."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha

PUB = ROOT/'reports_v3/asr_v18'
STATES = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY',
          'PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY']


def read(name): return json.loads((ROOT/name).read_text())


def key(row): return (row['account'],int(row['batch_id']),row['symbol'],row['ex_date'])


def due_before_cutoff(closed, due_date, cutoff):
    return not closed and pd.notna(due_date) and bool(due_date) and due_date < cutoff


def original_history():
    result = defaultdict(list)
    sources = [(14,'cash_settlement','cases'),(15,'legacy_distribution','cash_cases'),
               (15,'legacy_distribution','contracts'),(16,'targeted_settlement','cases'),(17,'share_expansion','cases')]
    for version,spec_name,name in sources:
        targets = read(f'research/asr_v{version}_{spec_name}.json')['targets']
        artifact = f'reports_v3/asr_v{version}/{name}.json';cases = read(artifact)
        if name == 'contracts' or version >= 16: assert len(cases) == len(targets)
        for i,c in enumerate(cases):
            indices = c['target_indices'] if 'target_indices' in c else [i]
            for idx in indices:
                t = targets[idx]
                assert (c['account'],c['symbol']) == (t['account'],t['symbol'])
                if 'batch_ids' in c: assert t['batch_id'] in c['batch_ids']
                if name == 'contracts' or version >= 16: assert all(c[k] == v for k,v in t.items())
                status = c['status']
                if status in ['PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST','PASS_LEGACY_CASH_SCENARIO_ONLY','PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY']:
                    state = 'LOCAL_SCENARIO_PASS'
                elif status == 'REJECTED': state = 'EXPLICIT_REJECTION'
                else:
                    assert name == 'contracts' and status in ['CASH_CASES_BELOW','CONTRACT_ONLY_BLOCKED'];state = 'CONTRACT_ONLY'
                ident = c.get('case_id','target_'+str(c['target_index']) if 'target_index' in c else '')
                result[key(t)].append(dict(version=version,artifact=artifact,case_id=ident,
                    mode=c.get('mode','contract' if name == 'contracts' else 'target'),
                    state=state,original_status=status,reason=c.get('reason','')))
    for hs in result.values():
        hs.sort(key=lambda h:(h['version'],h['artifact'],h['case_id']))
        assert len(hs) == len({(h['artifact'],h['case_id']) for h in hs})
    return result


def statistics(records):
    return dict(associations=len(records),distinct_events=len({(r['symbol'],r['ex_date']) for r in records}),
        state_counts={s:sum(r['state'] == s for r in records) for s in STATES},
        passed_events=len({(r['symbol'],r['ex_date']) for r in records if r['state'] == 'LOCAL_SCENARIO_PASS'}),
        primary_date_associations=sum(r['date_primary_verified'] for r in records))


def audit():
    path = ROOT/'research/asr_v18_settlement_coverage.json'
    assert path.read_bytes() == subprocess.check_output(['git','show','a9f47ea:research/asr_v18_settlement_coverage.json'],cwd=ROOT)
    spec = json.loads(path.read_text())
    for p,h in spec['frozen_sha256'].items(): assert sha(ROOT/p) == h,p
    summary = read('reports_v3/asr_v18/summary.json')
    for p,h in summary['output_sha256'].items(): assert sha(ROOT/p) == h,p
    catalog = pd.read_csv(ROOT/'data_research/asr_v13/canonical_event_catalog.csv').fillna('')
    assert not catalog.duplicated(['symbol','ex_date']).any()
    grouped = {s:list(g.itertuples(index=False)) for s,g in catalog.groupby('symbol')}
    expected = {};expected_overdue = {}
    for run in read('reports_v3/asr_v11/summary.json')['runs']:
        batches = pd.read_csv(ROOT/'data_research/asr_v11'/(run['id']+'__batches.csv'),
            usecols=['batch_id','symbol','entry_date','exit_date','due_date','closed','overdue']).fillna('')
        for b in batches.itertuples(index=False):
            if due_before_cutoff(b.closed,b.due_date,spec['evidence_cutoff']):
                assert b.overdue is True or b.overdue == True
                expected_overdue[(run['id'],int(b.batch_id),b.symbol)] = b
            for e in grouped.get(b.symbol,[]):
                held = (b.entry_date <= e.record_date <= spec['evidence_cutoff'] and (not b.exit_date or b.exit_date > e.record_date)
                        if e.record_date else b.entry_date < e.ex_date <= spec['evidence_cutoff'] and (not b.exit_date or b.exit_date >= e.ex_date))
                if held:
                    k = (run['id'],int(b.batch_id),b.symbol,e.ex_date);assert k not in expected
                    expected[k] = dict(account=run['id'],batch_id=int(b.batch_id),symbol=b.symbol,ex_date=e.ex_date,
                        record_date=e.record_date,entry_date=b.entry_date,exit_date=b.exit_date,primary=bool(e.primary_event_verified))
    frame = pd.read_csv(PUB/'coverage.csv').fillna('');records = frame.to_dict('records')
    assert len(records) == len(expected) == spec['expected_associations']
    assert {key(r) for r in records} == set(expected)
    assert len({(r['symbol'],r['ex_date']) for r in records}) == spec['expected_observed_events']
    history = original_history();assert set(history) <= set(expected)
    review = read('research/asr_v13_reviewed_actions.json')
    dates = {(e['symbol'],e['ex_date']) for e in review['identities']+review['terms']+review['rights_contracts']}
    modern = {(e['symbol'],e['ex_date']) for e in read('research/asr_v14_cash_settlement.json')['targets']}
    contracts = {(e['symbol'],e['ex_date']):e['kind'] for e in read('reports_v3/asr_v15/contracts.json')}
    for r in records:
        k = key(r);source = expected[k];event = (r['symbol'],r['ex_date'])
        assert all(r[c] == source[c] for c in ['record_date','entry_date','exit_date'])
        assert r['model'] == r['account'].split('__')[0] and r['slippage_bps'] == int(r['account'].split('__')[1][:-3])
        hs = history.get(k,[]);assert json.loads(r['history_json']) == hs
        assert r['legacy_action_catalog_verified'] == source['primary']
        primary_date = source['primary'] or event in dates;assert r['date_primary_verified'] == primary_date
        versions = defaultdict(list)
        for h in hs:
            if h['state'] != 'CONTRACT_ONLY': versions[h['version']].append(h)
        for items in versions.values(): assert len({(h['state'],h['reason']) for h in items}) == 1
        selected = versions[max(versions)] if versions else hs
        state = selected[0]['state'] if selected else 'PRIMARY_ACTION_NOT_REPLAYED_V11' if source['primary'] else 'PRIMARY_DATES_ONLY' if primary_date else 'PROVIDER_CANDIDATE_ONLY'
        assert r['state'] == state
        assert json.loads(r['current_refs_json']) == [h['artifact']+'#'+h['case_id'] for h in selected]
        assert json.loads(r['current_reasons_json']) == sorted({h['reason'] for h in selected if h['reason']})
        group = contracts[event] if event in contracts else 'modern_cash' if event in modern else 'preexisting_primary_action' if source['primary'] else 'primary_dates_only' if primary_date else 'provider_candidate'
        assert r['evidence_group'] == group
        assert not any(r[f] for f in ['account_allocation_verified','account_cash_tax_verified','full_strategy_replay_qualified'])
    assert all(summary[k] == v for k,v in statistics(records).items())
    for by,col in [('by_model','model'),('by_account','account'),('by_evidence_group','evidence_group')]:
        independent = {value:statistics([r for r in records if r[col] == value]) for value in sorted({r[col] for r in records})}
        assert summary[by] == independent
    event_rows = pd.read_csv(PUB/'events.csv').to_dict('records');assert len(event_rows) == spec['expected_observed_events']
    assert {(e['symbol'],e['ex_date']) for e in event_rows} == {(r['symbol'],r['ex_date']) for r in records}
    for e in event_rows:
        rows = [r for r in records if (r['symbol'],r['ex_date']) == (e['symbol'],e['ex_date'])]
        assert e['associations'] == len(rows) and e['models'] == ','.join(sorted({r['model'] for r in rows}))
        for col in ['record_date','evidence_group','date_primary_verified','legacy_action_catalog_verified']:
            assert all(r[col] == e[col] for r in rows)
        for state in STATES: assert e[state] == sum(r['state'] == state for r in rows)
    assert summary['primary_date_events'] == sum(e['date_primary_verified'] for e in event_rows)
    assert summary['provider_only_date_events'] == sum(not e['date_primary_verified'] for e in event_rows)
    assert summary['legacy_verified_action_events'] == sum(e['legacy_action_catalog_verified'] for e in event_rows)
    assert summary['source_history_references'] == sum(map(len,history.values()))
    overdue = pd.read_csv(PUB/'overdue.csv').fillna('').to_dict('records')
    assert len(overdue) == len(expected_overdue) == spec['expected_overdue_batches']
    assert {(r['account'],int(r['batch_id']),r['symbol']) for r in overdue} == set(expected_overdue)
    exits = {e['symbol']:e for e in read('research/asr_v12_reviewed_exits.json')['cases']}
    fixture = read('reports_v3/asr_v12/share_exchange_fixtures.json');exchange = fixture['event']
    for r in overdue:
        b = expected_overdue[(r['account'],int(r['batch_id']),r['symbol'])];e = exits.get(r['symbol'])
        assert (r['entry_date'],r['due_date'],r['exit_date'],r['model']) == (b.entry_date,b.due_date,b.exit_date,r['account'].split('__')[0])
        is_exchange = r['symbol'] == exchange['old_symbol']
        assert r['evidence_kind'] == ('EXCHANGE_FIXTURE_NOT_MODEL_ORDER' if is_exchange else 'PUBLIC_EXIT_PATH_ACCOUNT_UNKNOWN' if e else 'EXIT_PATH_UNREVIEWED')
        assert r['successor_symbol'] == (exchange['new_symbol'] if is_exchange else e['successor_code'] if e else '')
        assert r['announced_first_trading_date'] == (exchange['first_listing_date'] if is_exchange else e['announced_transfer_start_date'] if e else '')
        assert not r['account_receipt_verified'] and not r['automatic_close_allowed']
        assert all(r[col] == '' for col in ['actual_physical_quantity','actual_sale_date','actual_recovery_cny'])
    assert summary['overdue_batches'] == len(overdue) and summary['overdue_by_model'] == dict(Counter(r['model'] for r in overdue))
    auxiliary = read('reports_v3/asr_v18/auxiliary_evidence.json')
    assert auxiliary['fixture_count'] == len(fixture['fixtures']) and auxiliary['fractional_bound_count'] == len(fixture['fractional_bounds'])
    assert not fixture['model_orders_used'] and not auxiliary['model_orders_used'] and not auxiliary['actual_custody_allocation_verified'] and not auxiliary['actual_recovery_verified']
    assert auxiliary['association_coverage_contribution'] == 0 and auxiliary['earlier_v8_account_diagnostics_do_not_certify_v11_orders']
    assert summary['status'] == 'PAPER_ONLY_BLOCKED' and summary['qualified_win_rate'] is None
    assert not any(summary[k] for k in ['complete_event_coverage','strict_pit_complete','real_brokerage_reconciliation',
        'original_overdue_batches_closed','live_trading_approved','model_retrained','new_market_backtest','network_requests'])
    tests = read('reports_v3/asr_v18/test_results.json');assert tests['passed'] and tests['model_unchanged']
    source_files = ['asr_coverage_v18.py','audit_asr_coverage_v18.py','test_coverage_v18.py','test_coverage_release_v18.py']
    result = dict(name='asr',status='PASS_CANONICAL_COVERAGE_FULL_MODEL_BLOCKED',audited_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit='a9f47ea',independently_reconstructed_associations=len(expected),observed_events=len(event_rows),
        overdue_batches=len(overdue),frozen_assets_checked=len(spec['frozen_sha256']),source_history_references=sum(map(len,history.values())),
        duplicate_associations=0,membership_difference=0,state_or_history_difference=0,new_market_backtest=False,
        qualified_win_rate=None,live_trading_approved=False,network_requests=0,regression_tests=tests['tests_run'],external_review='NOT_USED_USER_REQUEST',
        source_sha256={p:sha(ROOT/p) for p in source_files},
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in [path]+sorted(PUB.glob('*')) if p.is_file() and p.name != 'coverage_audit.json'})
    dump(PUB/'coverage_audit.json',result);print(json.dumps(result,ensure_ascii=False,indent=2));return result


if __name__ == '__main__': audit()
