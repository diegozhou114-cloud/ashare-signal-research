"""Independent persisted candidate/receipt arithmetic and immutable-artifact audit."""
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha


def run():
    pub = ROOT/'reports_v3/asr_v7';data = ROOT/'data_research/asr_v7'
    universe = json.loads((pub/'historical_universe.json').read_text())
    for path, expected in universe['input_sha256'].items(): assert sha(ROOT/path) == expected, path
    for name, expected in universe['output_sha256'].items(): assert sha(data/'universe'/name) == expected, name
    intervals = pd.read_csv(data/'universe/identity_intervals.csv').fillna('')
    daily = pd.read_csv(data/'universe/daily_candidate_counts.csv')
    assert intervals.symbol.is_unique and len(intervals) == universe['union_codes']
    assert not intervals.strict_pit_eligible.any() and not intervals.tradable_qualified.any()
    start = pd.to_datetime(intervals.candidate_from, errors='coerce')
    end = pd.to_datetime(intervals.candidate_until_exclusive, errors='coerce')
    for row in daily.itertuples():
        day = pd.Timestamp(row.date)
        pool = intervals[start.notna() & start.le(day) & (end.isna() | end.gt(day))]
        assert len(pool) == row.candidate_codes == pool.lineage_id.nunique()
        assert row.strict_pit_qualified_codes == row.tradable_qualified_codes == 0
    changes = json.loads((ROOT/'research/asr_v7_code_lineage.json').read_text())
    lookup = intervals.set_index('symbol')
    for e in changes:
        assert lookup.loc[e['old_symbol'],'candidate_until_exclusive'] == e['effective_date']
        assert lookup.loc[e['new_symbol'],'candidate_from'] == e['effective_date']
        assert lookup.loc[e['old_symbol'],'lineage_id'] == lookup.loc[e['new_symbol'],'lineage_id']
    manifest = json.loads((data/'lifecycle/manifest.json').read_text())
    assert sha(ROOT/'asr_lifecycle_ingest.py') == manifest['source_sha256']
    for r in manifest['results']:
        assert r['ok']
        for attempt, a in enumerate(r['attempts'], 1):
            if 'file' in a: assert sha(data/'lifecycle'/a['file']) == a['sha256']
            stem = r['kind']+('_'+r['date'] if r['date'] else '')+f'__attempt{attempt}'
            assert sha(data/'lifecycle'/(stem+'.log')) == a['log_sha256']
        assert sha(data/'lifecycle'/r['file']) == r['sha256']
    primary = json.loads((data/'primary/manifest.json').read_text())
    assert len(primary) <= 80
    for r in primary:
        if 'file' in r: assert sha(data/'primary'/r['file']) == r['sha256']
    exposure = json.loads((pub/'event_exposure.json').read_text())
    assert sha(ROOT/'asr_action_priority.py') == exposure['source_sha256']
    for path, expected in exposure['input_sha256'].items(): assert sha(ROOT/path) == expected, path
    for name, expected in exposure['output_sha256'].items(): assert sha(data/'actions'/name) == expected, name
    actions = pd.read_csv(data/'actions/unique_holding_events.csv')
    assert len(actions) == exposure['unique_events']
    catalog = json.loads((ROOT/'research/asr_v7_verified_cash_events.json').read_text())
    rules = json.loads((ROOT/'research/asr_v7_primary_rules.json').read_text())
    for e in catalog+changes+rules['rules']:
        path = e.get('primary_file', e.get('file'))
        expected = e.get('primary_sha256', e.get('sha256'))
        if path: assert sha(ROOT/path) == expected
        assert any(r.get('ok') and r['sha256'] == expected for r in primary)
    discovery = json.loads((data/'actions/discovery_manifest.json').read_text())
    for r in discovery:
        for i, a in enumerate(r['attempts'], 1):
            if 'file' in a: assert sha(data/'actions'/a['file']) == a['sha256']
            assert sha(data/'actions'/(r['name']+f'__attempt{i}.log')) == a['log_sha256']
    reviewed = {(e['symbol'], e['ex_date']) for e in catalog}
    exposed = set(zip(actions.symbol, actions.factor_observed_date))
    assert reviewed.issubset(exposed)
    evidence = json.loads((pub/'settlement_scenarios.json').read_text())
    for path, expected in evidence['input_sha256'].items(): assert sha(ROOT/path) == expected, path
    events = {e['event_id']:e for e in catalog}
    cmb = json.loads((ROOT/'research/asr_v6_verified_cash_event.json').read_text());events[cmb['event_id']] = cmb
    for case in evidence['results']:
        event = events[case['event_id']];D = Decimal
        raw_path = ROOT/'data_research/time_extension_v4/bars'/(case['symbol']+'.csv')
        assert sha(raw_path) == case['raw_bar_sha256']
        raw_prices = pd.read_csv(raw_path, dtype=str).set_index('date')
        cash = D(str(case['initial_cash_cny']));shares = 0;gross = D(event['cash_per_share'])*case['quantity']
        for snapshot in case['snapshots']:
            day = snapshot['date']
            receipts = [r for r in case['receipts'] if r['date'] == day]
            cash += sum((D(r['cash_delta']) for r in receipts), D(0))
            for r in receipts:
                if r['kind'] == 'buy': shares += r['quantity']
                if r['kind'] == 'sell': shares -= r['quantity']
                if r['kind'] in ['buy', 'sell']:
                    assert D(r['price']) == D(raw_prices.loc[day,'raw_open'])
                    notional = D(r['quantity'])*D(r['price'])
                    cent = lambda v:v.quantize(D('.01'), rounding=ROUND_HALF_UP)
                    transfer_rate = D('.00002') if day < '2022-04-29' else D('.00001')
                    fees = cent(max(D(5), notional*D('.0003')))+cent(notional*transfer_rate)
                    if r['kind'] == 'sell': fees += cent(notional*(D('.001') if day < '2023-08-28' else D('.0005')))
                    assert fees == D(r['fees'])
                    expected_delta = cent(-notional-fees if r['kind'] == 'buy' else notional-fees)
                    assert D(r['cash_delta']) == expected_delta
                if r['kind'] == 'cash_dividend':
                    assert day >= event['pay_date'] and D(r['cash_delta']) == gross
                    assert r['credit_timing'] == 'conservative_session_close'
            assert cash == D(snapshot['cash']) and cash >= 0
            assert shares == snapshot['physical_shares'][case['symbol']] == snapshot['tax_shares'][case['symbol']]
            assert D(snapshot['stock_value']) == D(raw_prices.loc[day,'raw_close'])*shares
            expected = cash+D(snapshot['stock_value'])+D(snapshot['dividend_receivable'])-D(snapshot['dividend_tax_reserve'])
            assert expected == D(snapshot['nav_cny'])
            assert max(D(0), cash-D(snapshot['dividend_tax_reserve'])) == D(snapshot['available_cash'])
            if day == event['ex_date']: assert D(snapshot['locked_tax']) == 0
        assert shares == 0 and D(case['final_snapshot']['locked_tax']) == gross*D('.20')
        assert not any(r['kind'] == 'tax_debit' for r in case['receipts'])
    # Prior evidence files are not adapted to new implementation fingerprints.
    v6 = json.loads((ROOT/'reports_v3/asr_v6/data_qualification.json').read_text())
    for name, expected in v6['output_sha256'].items(): assert sha(ROOT/'data_research/asr_v6/qualified'/name) == expected, name
    v6_scenario = json.loads((ROOT/'reports_v3/asr_v6/settlement_scenario.json').read_text())
    assert sha(ROOT/'cash_settlement.py') == v6_scenario['ledger_sha256']
    original = ROOT/'data_research/time_extension_v4'
    old = json.loads((original/'manifest.json').read_text())
    for name, expected in old['files'].items(): assert sha(original/'bars'/name) == expected, name
    v5 = json.loads((ROOT/'reports_v3/asr_v5/summary.json').read_text())
    for path, expected in v5['source_sha256'].items(): assert sha(ROOT/path) == expected, path
    for name, expected in v5['all_output_sha256'].items(): assert sha(ROOT/'data_research/asr_v5/results'/name) == expected, name
    assert sha(original/'results/lightgbm_full66_h5_scores.pkl') == v5['baseline_source_sha256']
    assert sha(ROOT/'models_v3/bundle.joblib') == v5['frozen_production_model_sha256']
    result = dict(status='PASSED', auditor_sha256=sha(Path(__file__)),
        daily_sessions_checked=len(daily), identity_candidates=len(intervals), primary_code_changes=len(changes),
        primary_request_attempts=len(primary), primary_http_successes=sum(r['ok'] for r in primary),
        primary_failures_preserved=sum(not r['ok'] for r in primary),
        primary_rule_documents=len(rules['rules']), priority_disclosure_searches=len(discovery),
        discovery_documents=sum(len(r['documents']) for r in discovery),
        baseline_exposed_unique_events=len(actions), new_primary_exposed_events=len(reviewed),
        reviewed_exposure_fraction=len(reviewed)/len(exposed), primary_event_fixtures=len(evidence['results']),
        original_v6_outputs_unchanged=len(v6['output_sha256']), original_bar_files_unchanged=len(old['files']),
        original_alpha_execution_sources_unchanged=len(v5['source_sha256']),
        old_v5_outputs_unchanged=len(v5['all_output_sha256']),
        production_bundle_sha256=sha(ROOT/'models_v3/bundle.joblib'),
        old_v6_ledger_unchanged=True, new_win_rate=None, strict_pit_qualified=False,
        full_asr_replay=False, actual_brokerage_reconciliation=False,
        checks=['Every-session one-code-per-economic-lineage candidate counts',
            'Primary effective code boundaries, immutable input/output receipts',
            'Cash-flow sum, physical/tax shares, reserve and NAV independently reconciled',
            'Every fixture trade/mark matches immutable raw historical open/close; explicit fee scenario arithmetic',
            'No cash at open on payment date, no invented tax debit or synthetic shares',
            'Original model, bars, source algorithms, predictions and results preserved'])
    dump(pub/'integrity_audit.json', result)
    print('V7 AUDIT PASSED', len(daily), 'sessions;', len(evidence['results']), 'cash fixtures')
    return result


if __name__ == '__main__': run()
