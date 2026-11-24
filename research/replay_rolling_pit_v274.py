"""Rebuild affected top-20 accounts after the confirmed PIT exclusion."""
import gzip
import json
import sys
from unittest.mock import patch

import replay_rolling_legacy_transfer as legacy
import replay_rolling_modern_transfers_v273 as prior
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, key, read, sha, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    cutoff = read(spec['rolling_scores'])
    assert cutoff['status'] == 'FILTERED_AFFIRMATIVE_PRE_EFFECTIVE_EXIT_NOTICES'
    confirmed_dates = read(spec['issuer_record_dates'])['accepted_events']
    base = prior.enriched.rolling
    engine, run_all = base.engine, base.run_all
    changed = {model:set(dates) for model, dates in cutoff['changed_top20_dates'].items()}
    with gzip.open(ROOT / spec['archived_ledger'], 'rt') as stream:
        archive = iter(map(json.loads, stream))
        current, differences, reused = None, [], 0

        def replay_changed(contract):
            execute_case, classify_case = engine.execute, engine.classify

            def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
                nonlocal current
                case = next(archive)
                before = case['result']
                day = sessions[0].date().isoformat()
                assert key(before) == (day, model, bps)
                affected = day in changed[model]
                current = (case, affected)
                if not affected:
                    return before, case['ledger']
                catalog = catalog.copy()
                for event in confirmed_dates:
                    mask = catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])
                    if mask.any():
                        assert mask.sum() == 1
                        catalog.loc[mask, 'record_date'] = event['record_date']
                        catalog.loc[mask, 'record_date_primary_verified'] = True
                return execute_case(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

            def classify(detail, *args):
                nonlocal current, reused
                case, affected = current
                current = None
                before = case['result']
                if not affected:
                    assert detail == case['ledger']
                    reused += 1
                    return before, case['proofs']
                result, proof = classify_case(detail, *args)
                def order(ledger):
                    return [r['symbol'] for r in sorted(ledger['candidates'], key=lambda r:r['rank'])]
                old, new = order(case['ledger']), order(detail)
                assert old != new and len(old) == len(new) == 20 and key(result) == key(before)
                differences.append(dict(identity=key(result), excluded=sorted(set(old)-set(new)),
                    replacement=sorted(set(new)-set(old)), old_net_return=before['net_return'],
                    new_net_return=result['net_return']))
                return result, proof

            with patch.object(engine, 'execute', execute), patch.object(engine, 'classify', classify):
                run_all(contract)

        def run_with_registered_ledgers(contract):
            with patch.object(base, 'run_all', replay_changed):
                legacy.run(contract)

        with patch.object(prior.previous, 'run', run_with_registered_ledgers):
            prior.run(protocol)
        tail = list(archive)
        assert len(tail) == 12 and all(row['ledger'] is None for row in tail)
    assert len(differences) == spec['expected_replays'] and reused + len(differences) + len(tail) == 8040
    report = ROOT / spec['report_directory'] / 'eligibility_checks.json'
    write(report, dict(status='PASS_FILTERED_RANKS_AND_ARCHIVED_CONTROLS', checked_at=utcnow(),
         reused_cases=reused, revised_cases=differences, qualified_win_rate=None))


if __name__ == '__main__':
    run(sys.argv[1])
