"""Canonical, non-performance coverage inventory for frozen v11 accounts."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha

REGISTRATION = 'a9f47ea'
SPEC = ROOT/'research/asr_v18_settlement_coverage.json'
PUB = ROOT/'reports_v3/asr_v18'
KEY = ['account','batch_id','symbol','ex_date']
STATES = ['LOCAL_SCENARIO_PASS','EXPLICIT_REJECTION','CONTRACT_ONLY',
          'PRIMARY_ACTION_NOT_REPLAYED_V11','PRIMARY_DATES_ONLY','PROVIDER_CANDIDATE_ONLY']
PASS_STATUSES = {'PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST',
                 'PASS_LEGACY_CASH_SCENARIO_ONLY','PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY'}


def load(path): return json.loads((ROOT/path).read_text())


def checked_spec():
    if SPEC.read_bytes() != subprocess.check_output(['git','show',REGISTRATION+':research/asr_v18_settlement_coverage.json'],cwd=ROOT):
        raise ValueError('Changed preregistration')
    spec = json.loads(SPEC.read_text())
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def identity(row): return (row['account'],int(row['batch_id']),row['symbol'],row['ex_date'])


def add_history(index, target, version, artifact, case):
    key = identity(target)
    if key not in index: raise ValueError('Case outside canonical exposures')
    if (case['account'],case['symbol']) != (target['account'],target['symbol']):
        raise ValueError('Wrong case account/symbol')
    if 'batch_ids' in case and int(target['batch_id']) not in case['batch_ids']:
        raise ValueError('Case does not include target batch')
    if 'batch_id' in case and int(target['batch_id']) != case['batch_id']:
        raise ValueError('Wrong case batch')
    status = case['status']
    if status in PASS_STATUSES: state = 'LOCAL_SCENARIO_PASS'
    elif status == 'REJECTED': state = 'EXPLICIT_REJECTION'
    elif status in ['CASH_CASES_BELOW','CONTRACT_ONLY_BLOCKED']: state = 'CONTRACT_ONLY'
    else: raise ValueError('Unknown case status: '+status)
    item = dict(version=version,artifact=artifact,case_id=case.get('case_id','target_'+str(case['target_index']) if 'target_index' in case else ''),
                mode=case.get('mode','contract' if state == 'CONTRACT_ONLY' else 'target'),state=state,
                original_status=status,reason=case.get('reason',''))
    if any((h['artifact'],h['case_id']) == (item['artifact'],item['case_id']) for h in index[key]):
        raise ValueError('Duplicate case reference')
    index[key].append(item)


def latest(history, fallback):
    active = [h for h in history if h['state'] != 'CONTRACT_ONLY']
    if not active: return ('CONTRACT_ONLY' if history else fallback),history
    for version in {h['version'] for h in active}:
        if len({(h['state'],h['reason']) for h in active if h['version'] == version}) != 1:
            raise ValueError('Conflicting same-version replay outcomes')
    version = max(h['version'] for h in active)
    selected = [h for h in active if h['version'] == version]
    return selected[0]['state'],selected


def build_history(exposures):
    index = {identity(r):[] for r in exposures.to_dict('records')}
    for version,spec_name,artifact in [(14,'cash_settlement','cases'),(15,'legacy_distribution','cash_cases')]:
        targets = load(f'research/asr_v{version}_{spec_name}.json')['targets']
        name = f'reports_v3/asr_v{version}/{artifact}.json'
        for c in load(name):
            for i in c['target_indices']: add_history(index,targets[i],version,name,c)
    name = 'reports_v3/asr_v15/contracts.json'
    for c in load(name): add_history(index,c,15,name,c)
    for version in [16,17]:
        name = f'reports_v3/asr_v{version}/cases.json'
        for c in load(name): add_history(index,c,version,name,c)
    return index


def coverage_rows(exposures, history):
    for field in ['primary_event_verified','record_date_primary_verified_v12','identity_primary_verified_v13']:
        if not exposures[field].isin([True,False]).all(): raise ValueError('Unknown evidence flag: '+field)
    terms = {(r['symbol'],r['ex_date']):r for r in load('research/asr_v13_reviewed_actions.json')['terms']}
    contracts = {(r['symbol'],r['ex_date']):r['kind'] for r in load('reports_v3/asr_v15/contracts.json')}
    rows = []
    for r in exposures.sort_values(KEY).to_dict('records'):
        primary = bool(r['primary_event_verified'])
        primary_date = primary or bool(r['record_date_primary_verified_v12']) or bool(r['identity_primary_verified_v13'])
        fallback = 'PRIMARY_ACTION_NOT_REPLAYED_V11' if primary else 'PRIMARY_DATES_ONLY' if primary_date else 'PROVIDER_CANDIDATE_ONLY'
        hs = sorted(history[identity(r)],key=lambda h:(h['version'],h['artifact'],h['case_id']))
        state,current = latest(hs,fallback);event = (r['symbol'],r['ex_date'])
        if event in contracts: group = contracts[event]
        elif event in terms: group = 'modern_cash'
        else: group = 'preexisting_primary_action' if primary else 'primary_dates_only' if primary_date else 'provider_candidate'
        rows.append({**{k:r[k] for k in KEY+['record_date','entry_date','exit_date']},
            'model':r['account'].split('__')[0],'slippage_bps':int(r['account'].split('__')[1].removesuffix('bps')),
            'evidence_group':group,'date_primary_verified':primary_date,'legacy_action_catalog_verified':primary,
            'state':state,'current_reasons_json':json.dumps(sorted({h['reason'] for h in current if h['reason']})),
            'current_refs_json':json.dumps([h['artifact']+'#'+h['case_id'] for h in current]),
            'history_json':json.dumps(hs,ensure_ascii=False,separators=(',',':')),
            'account_allocation_verified':False,'account_cash_tax_verified':False,'full_strategy_replay_qualified':False})
    return pd.DataFrame(rows)


def counts(frame):
    return dict(associations=len(frame),distinct_events=len(frame[['symbol','ex_date']].drop_duplicates()),
                state_counts={state:int(frame.state.eq(state).sum()) for state in STATES},
                passed_events=len(frame[frame.state.eq('LOCAL_SCENARIO_PASS')][['symbol','ex_date']].drop_duplicates()),
                primary_date_associations=int(frame.date_primary_verified.sum()))


def overdue_rows(spec):
    exits = {e['symbol']:e for e in load('research/asr_v12_reviewed_exits.json')['cases']}
    exchange = load('reports_v3/asr_v12/share_exchange_fixtures.json')['event'];rows = []
    for run in load('reports_v3/asr_v11/summary.json')['runs']:
        b = pd.read_csv(ROOT/'data_research/asr_v11'/(run['id']+'__batches.csv'),
                        usecols=['batch_id','symbol','entry_date','due_date','exit_date','closed','overdue'])
        selected = b[~b.closed & b.due_date.lt(spec['evidence_cutoff'])]
        if not selected.overdue.eq(True).all(): raise ValueError('Overdue date/flag mismatch')
        for r in selected.to_dict('records'):
            is_exchange = r['symbol'] == exchange['old_symbol'];e = exits.get(r['symbol'])
            rows.append(dict(account=run['id'],model=run['id'].split('__')[0],batch_id=int(r['batch_id']),symbol=r['symbol'],
                entry_date=r['entry_date'],due_date=r['due_date'],exit_date=r['exit_date'],
                evidence_kind='EXCHANGE_FIXTURE_NOT_MODEL_ORDER' if is_exchange else 'PUBLIC_EXIT_PATH_ACCOUNT_UNKNOWN' if e else 'EXIT_PATH_UNREVIEWED',
                successor_symbol=exchange['new_symbol'] if is_exchange else e['successor_code'] if e else '',
                announced_first_trading_date=exchange['first_listing_date'] if is_exchange else e['announced_transfer_start_date'] if e else '',
                account_receipt_verified=False,actual_physical_quantity=None,actual_sale_date=None,actual_recovery_cny=None,automatic_close_allowed=False))
    return pd.DataFrame(rows).sort_values(['account','batch_id']).reset_index(drop=True)


def run():
    spec = checked_spec();PUB.mkdir(exist_ok=True)
    exposures = pd.read_csv(ROOT/'data_research/asr_v13/holding_event_exposures.csv')
    if exposures.duplicated(KEY).any(): raise ValueError('Duplicate canonical association')
    history = build_history(exposures);frame = coverage_rows(exposures,history);overdue = overdue_rows(spec)
    if (len(frame),len(frame[['symbol','ex_date']].drop_duplicates()),frame.account.nunique(),len(overdue)) != (
            spec['expected_associations'],spec['expected_observed_events'],spec['expected_accounts'],spec['expected_overdue_batches']):
        raise ValueError('Registered population changed')
    frame.to_csv(PUB/'coverage.csv',index=False);overdue.to_csv(PUB/'overdue.csv',index=False)
    events = []
    for (symbol,day),g in frame.groupby(['symbol','ex_date'],sort=True):
        if g[['record_date','date_primary_verified','legacy_action_catalog_verified','evidence_group']].drop_duplicates().shape[0] != 1:
            raise ValueError('Conflicting canonical event evidence')
        events.append(dict(symbol=symbol,ex_date=day,record_date=g.record_date.iloc[0],evidence_group=g.evidence_group.iloc[0],
            date_primary_verified=bool(g.date_primary_verified.iloc[0]),legacy_action_catalog_verified=bool(g.legacy_action_catalog_verified.iloc[0]),
            associations=len(g),models=','.join(sorted(set(g.model))),**{s:int(g.state.eq(s).sum()) for s in STATES}))
    pd.DataFrame(events).to_csv(PUB/'events.csv',index=False)
    fixture = load('reports_v3/asr_v12/share_exchange_fixtures.json')
    auxiliary = dict(exchange_fixture_source='reports_v3/asr_v12/share_exchange_fixtures.json',
        fixture_count=len(fixture['fixtures']),fractional_bound_count=len(fixture['fractional_bounds']),
        model_orders_used=fixture['model_orders_used'],actual_custody_allocation_verified=fixture['actual_custody_allocation_verified'],
        actual_recovery_verified=fixture['actual_recovery_verified'],association_coverage_contribution=0,
        earlier_v8_account_diagnostics_do_not_certify_v11_orders=True)
    if auxiliary['model_orders_used'] or auxiliary['actual_recovery_verified']: raise ValueError('Fixture scope changed')
    dump(PUB/'auxiliary_evidence.json',auxiliary)
    summary = dict(name='asr',phase=spec['phase'],status='PAPER_ONLY_BLOCKED',generated_at=datetime.now(timezone.utc).isoformat(),
        preregistration_commit=REGISTRATION,**counts(frame),accounts=int(frame.account.nunique()),
        primary_date_events=sum(e['date_primary_verified'] for e in events),
        provider_only_date_events=sum(not e['date_primary_verified'] for e in events),
        legacy_verified_action_events=sum(e['legacy_action_catalog_verified'] for e in events),
        source_history_references=sum(map(len,history.values())),
        by_model={m:counts(g) for m,g in frame.groupby('model',sort=True)},
        by_account={m:counts(g) for m,g in frame.groupby('account',sort=True)},
        by_evidence_group={m:counts(g) for m,g in frame.groupby('evidence_group',sort=True)},
        overdue_batches=len(overdue),overdue_by_model=dict(Counter(overdue.model)),
        no_new_primary_evidence=True,new_market_backtest=False,model_retrained=False,qualified_win_rate=None,
        complete_event_coverage=False,strict_pit_complete=False,real_brokerage_reconciliation=False,
        original_overdue_batches_closed=0,live_trading_approved=False,network_requests=0,external_review='NOT_USED_USER_REQUEST',
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'coverage.csv',PUB/'events.csv',PUB/'overdue.csv',PUB/'auxiliary_evidence.json']})
    dump(PUB/'summary.json',summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ['by_account','output_sha256']},ensure_ascii=False,indent=2));return summary


if __name__ == '__main__': run()
