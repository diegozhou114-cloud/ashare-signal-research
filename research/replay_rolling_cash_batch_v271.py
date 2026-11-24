"""Settle affected cash cases and preserve all archived comparison controls."""
from decimal import Decimal
import gzip
import json
import sys
from unittest.mock import patch

import replay_rolling_legacy_transfer as previous
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from audit_verified_modern_cash_rounding import verify_claim
from replay_verified_modern_cash import verified_events
from run_cash_conservation_v139 import ROOT, key, read, sha, write
from run_rights_replay_v113 import rows


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    accepted = verified_events(spec['new_cash_proof'])
    cash_events = {(item['symbol'], item['ex_date']):item for item in accepted}
    old_dates = {tuple(item['identity']):item for item in read(spec['record_date_checks'])['cases']}
    base = previous.enriched.rolling
    engine, run_all = base.engine, base.run_all
    with gzip.open(ROOT / spec['archived_ledger'], 'rt') as stream:
        archive = iter(map(json.loads, stream))
        current, applied, reused = None, [], 0

        def replay_cases(contract):
            execute_case, classify_case = engine.execute, engine.classify

            def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
                nonlocal current
                case = next(archive)
                old, identity = case['result'], (sessions[0].date().isoformat(), model, bps)
                assert key(old) == identity
                stop = old.get('first_interruption') or {}
                event = cash_events.get((stop.get('symbol'), stop.get('ex_date')))
                if stop.get('reason') != 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE':
                    event = None
                current = (case, event)
                if event is None:
                    return old, case['ledger']
                assert old['net_return'] is None and stop['record_date'] == event['record_date']
                old_date = old_dates.get(identity)
                if old_date:
                    mask = catalog.symbol.eq(old_date['symbol']) & catalog.record_date.eq(old_date['date'])
                    assert mask.sum() == 1
                    catalog = catalog.copy()
                    catalog.loc[mask, 'record_date_primary_verified'] = True
                return execute_case(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

            def classify(detail, *args):
                nonlocal current, reused
                case, event = current
                current = None
                if event is None:
                    assert detail == case['ledger']
                    reused += 1
                    return case['result'], case['proofs']
                result, proof = classify_case(detail, *args)
                old, record = case['ledger'], event['record_date']
                assert old['candidates'] == detail['candidates']
                for column in ('orders', 'equity'):
                    assert rows([row for row in old[column] if row['date'] < record]) == rows(
                        [row for row in detail[column] if row['date'] < record])
                assert [row for row in old['simulated_journal'] if row['date'] < record] == [
                    row for row in detail['simulated_journal'] if row['date'] < record]
                claim, = [row for row in detail['claims'] if row['event']['event_id'] == event['event_id']]
                checked = verify_claim(event, detail, claim)
                if result['net_return'] is not None:
                    assert Decimal(result['net_pnl_cny']) == Decimal(result['end_cash_cny']) - Decimal(200000)
                applied.append(dict(identity=key(result), net_pnl_cny=result['net_pnl_cny'], **checked))
                return result, proof

            with patch.object(engine, 'execute', execute), patch.object(engine, 'classify', classify):
                run_all(contract)

        with patch.object(base, 'run_all', replay_cases):
            previous.run(protocol)
        immature = list(archive)
        assert len(immature) == 12 and all(row['ledger'] is None for row in immature)
    assert len(applied) == spec['expected_replays'] and reused + len(applied) + len(immature) == 8040
    report = ROOT / spec['report_directory'] / 'cash_claim_checks.json'
    write(report, dict(status='PASS_REGISTERED_CASH_CLAIMS_AND_CONTROL_TRACES', checked_at=utcnow(),
        archived_cases_reused=reused, cases=applied, newly_settled=sum(r['net_pnl_cny'] is not None for r in applied),
        qualified_win_rate=None))


if __name__ == '__main__':
    run(sys.argv[1])
