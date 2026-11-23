"""Frozen old-input parity followed by all12 new-source diagnostic accounts."""
from datetime import datetime, timezone
import json
import subprocess
import time

import pandas as pd

from asr_inputs_v35 import registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, verified_manifest
from physical_replay_v45 import PhysicalReplay
from run_asr_physical_v35 import FrozenFrames, json_value
from run_asr_physical_v36 import compare_csv, normalized_csv

OLD = ROOT/'data_research/asr_v46'
OUT = ROOT/'data_research/asr_v47'
PUB = ROOT/'reports_v3/asr_v47'


def checked_sources():
    name = 'research/asr_v47_replay_plan.json'
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',name],cwd=ROOT,text=True).strip()
    assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
    plan = json.loads((ROOT/name).read_text())
    for p, h in plan['input_sha256'].items():
        assert sha(ROOT/p) == h, p
    assert json.loads((PUB/'source_verification.json').read_text())['status'] == 'PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    return json.loads((PUB/'source_review.json').read_text())


def overlay_dates(catalog, review):
    result = catalog.copy()
    result['primary_date_source_v47'] = None
    result['record_date_before_v47'] = result.record_date
    for e in review['events']:
        mask = result.symbol.eq(e['symbol']) & result.ex_date.eq(e['ex_date'])
        assert mask.sum() == 1
        if not e['primary_dates_verified']:
            continue
        r = e['fields']['record_date']['value']
        assert e['primary_dates_verified'] and pd.Timestamp(e['announcement_date']) <= pd.Timestamp(r) < pd.Timestamp(e['ex_date'])
        result.loc[mask, 'record_date'] = r
        result.loc[mask, 'record_date_primary_verified'] = True
        result.loc[mask, 'primary_date_source_v47'] = e['implementation_source_id']
    return result


def new_events(review):
    audit = json.loads((PUB/'source_verification.json').read_text())
    assert not audit['settlement_candidates'] and not review['new_settlement_candidates']
    return []


def run():
    if (PUB/'summary.json').exists():
        raise FileExistsError('Successful v47 run exists; never overwrite')
    started = time.monotonic()
    registered_inputs(); verified_manifest()
    review = checked_sources()
    old_summary = json.loads((ROOT/'reports_v3/asr_v46/summary.json').read_text())
    for p, h in old_summary['output_sha256'].items():
        assert sha(ROOT/p) == h
    sessions = calendar()
    scores = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    cash = json.loads((ROOT/'data_research/asr_v35/cash_events.json').read_text())
    factors = pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    catalog = pd.read_csv(ROOT/'reports_v3/asr_v46/event_readiness.csv')
    inherited = json.loads((ROOT/'data_research/asr_v46/added_events.json').read_text())
    cash += [e for e in inherited if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in inherited if e.get('literal_mixed_coefficients')]
    frames, parity = FrozenFrames(), []
    for old in old_summary['accounts']:
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, catalog, cash, factors, mixed_events=mixed)
        summary, equity, orders, batches, candidates = replay.run()
        assert summary == {k:v for k,v in old.items() if k != 'account'}, old['account']
        for kind, f in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
            compare_csv(f, OLD/f'{old["account"]}__{kind}.csv')
        parity.append(dict(account=old['account'], status='PASS', full_calendar_rows=len(equity), candidates=len(candidates)))
        print('OLD_INPUT_PARITY', old['account'], 'PASS', flush=True)
    write_new(PUB/'old_executor_parity.json', dict(status='PASS', accounts=parity))
    updated = overlay_dates(catalog, review)
    added = new_events(review)
    cash += [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed += [e for e in added if e.get('literal_mixed_coefficients')]
    updated.to_csv(PUB/'event_readiness.csv', index=False)
    write_new(OUT/'added_events.json', inherited+added)
    summaries, outputs, exposures = [], {}, []
    for old in old_summary['accounts']:
        account = old['account']
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, updated, cash, factors, mixed_events=mixed)
        summary, equity, orders, batches, candidates = replay.run()
        summary['account'] = account
        first = min(old['first_interruption']['date'], '2013-06-06')
        compare_csv(equity, OLD/f'{account}__equity.csv', first)
        compare_csv(orders, OLD/f'{account}__orders.csv', first)
        prior = pd.read_csv(OLD/f'{account}__candidates.csv', dtype=str).fillna('')
        names = ['signal_date','symbol','rank','score']
        pd.testing.assert_frame_equal(normalized_csv(candidates[names]), normalized_csv(prior[names]), check_exact=True)
        for kind, f in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
            p = OUT/f'{account}__{kind}.csv'
            if p.exists():
                raise FileExistsError(p)
            f.to_csv(p, index=False)
            outputs[str(p.relative_to(ROOT))] = sha(p)
        p = OUT/f'{account}__ledger.json'
        write_new(p, json_value(dict(journal=replay.ledger.receipts, claims=replay.ledger.claims,
            physical_lots=replay.ledger.physical_lots, tax_lots=replay.ledger.tax_lots,
            tax_disposals=replay.ledger.tax_disposals, last_cash=replay.ledger.cash,
            last_ledger_session=replay.ledger.day, last_session_closed=replay.ledger.closed)))
        outputs[str(p.relative_to(ROOT))] = sha(p)
        for e in review['events']:
            date = e['fields']['record_date']['value']
            row = equity[equity.date.eq(date)] if e['primary_dates_verified'] else equity.iloc[:0]
            known = len(row) == 1 and row.iloc[0].state == 'KNOWN_DIAGNOSTIC'
            quantity = row.iloc[0].physical_shares.get(e['symbol'],0) if known else None
            claims = [c for c in replay.ledger.claims if c['event']['symbol'] == e['symbol'] and c['event']['ex_date'] == e['ex_date']]
            exposures.append(dict(account=account, symbol=e['symbol'], ex_date=e['ex_date'], record_date=date,
                record_close_known=known, physical_qty=quantity, claims=len(claims), paid_claims=sum(c['paid'] for c in claims),
                tax_paid_cny=str(sum((c['tax_paid'] for c in claims), 0)),
                claim_state='NO_ENTITLEMENT_ZERO_RECORD_HOLDING' if quantity == 0 else 'ACCOUNT_UNRESOLVED' if quantity is None else 'SUPPORTED_DIAGNOSTIC_CLAIM' if claims else 'UNKNOWN'))
        summaries.append(summary)
        print('ACCOUNT', account, json.dumps(summary), flush=True)
    pd.DataFrame(summaries).to_csv(PUB/'accounts.csv', index=False)
    pd.DataFrame(exposures).to_csv(PUB/'reviewed_event_exposures.csv', index=False)
    for p in [PUB/'event_readiness.csv',PUB/'accounts.csv',PUB/'reviewed_event_exposures.csv',PUB/'old_executor_parity.json',OUT/'added_events.json']:
        outputs[str(p.relative_to(ROOT))] = sha(p)
    requests = json.loads((PUB/'requests.json').read_text())+json.loads((PUB/'official_search/requests.json').read_text())
    write_new(PUB/'summary.json', dict(name='asr', phase='v47-primary-source-only-common-replay',
        generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED', registration_commit='216aac1',
        source_review_commit=subprocess.check_output(['git','log','-1','--format=%H','--','reports_v3/asr_v47/source_verification.json'],cwd=ROOT,text=True).strip(), replay_plan_commit=subprocess.check_output(
            ['git','log','-1','--format=%H','--','research/asr_v47_replay_plan.json'],cwd=ROOT,text=True).strip(),
        source_review_sha256=sha(PUB/'source_review.json'), unchanged_executor=True, v37_policy_preserved=True,
        primary_record_dates_overlaid=24, primary_record_dates_added=22, pure_cash_adapter_events=len(cash), mixed_adapter_events=len(mixed),
        capital_cny=200000, short_term_cap_fraction=1, sessions=len(sessions), quality_retained_instruments=3413,
        canonical_candidate_events=len(updated), old_observed_events=662, old_associations=2038,
        full_old_12_account_parity=True, unaffected_old_prefix_preserved=True, prefix_comparison_earliest_new_record_date='2013-06-06', full_candidate_choices_preserved=True,
        accounts=summaries, historical_results_already_observed=True, new_final_holdout=False, model_retrained=False,
        parameter_search=False, whole_history_net_metrics=None, qualified_win_rate=None, actual_broker_reconciled=False,
        mixed_tax_age_certified=False, all_action_types_supported=False, strict_pit_qualified=False, live_trading_approved=False,
        implementation_sha256={p:sha(ROOT/p) for p in ['physical_replay_v37.py','mixed_settlement_v37.py','physical_replay_v45.py','transfer_settlement_v45.py','run_asr_physical_v47.py','record_primary_v47.py','collect_primary_v47.py','test_source_adapters_v46.py']},
        output_sha256=outputs, network_requests=len(requests), failed_network_requests=sum(r['state']=='ERROR' or r.get('status_code',0)>=400 for r in requests),
        elapsed_seconds=time.monotonic()-started))


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json', dict(error=repr(exc)))
        raise
