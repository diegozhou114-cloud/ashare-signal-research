"""Replay only ledger cases affected by issuer record dates and certified zero positions."""
import gzip
import json
import sys
from unittest.mock import patch

import replay_rolling_legacy_transfer as previous
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, key, read, sha, write
from run_rights_replay_v113 import rows


def record_date_case(case, issuer_facts):
    stop = case['result'].get('first_interruption')
    if not stop or stop['reason'] != 'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT':
        return None
    event = issuer_facts.get((stop['symbol'], stop['ex_date']))
    if not event or stop['record_date'] != event['record_date']:
        return None
    date, symbol = event['record_date'], event['symbol']
    close = next((row for row in case['ledger']['equity'] if row['date'] == date
                  and row['state'] == 'KNOWN_DIAGNOSTIC'), None)
    if close is not None and not close['physical_shares'].get(symbol) and not close['tax_shares'].get(symbol):
        return event
    return None


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    facts = read(spec['issuer_record_dates'])
    assert facts['status'] == 'PASS_A_SHARE_PRIMARY_RECORD_DATES'
    by_action = {(e['symbol'], e['ex_date']): e for e in facts['accepted_events']}
    base = previous.enriched.rolling
    engine, run_all = base.engine, base.run_all
    with gzip.open(ROOT / spec['archived_ledger'], 'rt') as stream:
        archive = iter(map(json.loads, stream))
        current, applied, reused = None, [], 0

        def run_affected(contract):
            execute_case, classify_case = engine.execute, engine.classify

            def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
                nonlocal current
                case = next(archive)
                old = case['result']
                assert key(old) == (sessions[0].date().isoformat(), model, bps)
                event = record_date_case(case, by_action)
                current = (case, event)
                if event is None:
                    return old, case['ledger']
                assert old['net_return'] is None
                symbol, date, ex = (event[k] for k in ('symbol', 'record_date', 'ex_date'))
                mask = catalog.symbol.eq(symbol) & catalog.ex_date.eq(ex)
                assert mask.sum() == 1 and not any(
                    (a['symbol'], a['ex_date']) == (symbol, ex) for a in cash + mixed)
                catalog = catalog.copy()
                catalog.loc[mask, 'record_date'] = date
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
                date, symbol = event['record_date'], event['symbol']
                old = case['ledger']
                assert key(result) == key(case['result']) and old['candidates'] == detail['candidates']
                for column in ('orders', 'equity'):
                    assert rows([row for row in old[column] if row['date'] <= date]) == rows(
                        [row for row in detail[column] if row['date'] <= date])
                assert [row for row in old['simulated_journal'] if row['date'] <= date] == [
                    row for row in detail['simulated_journal'] if row['date'] <= date]
                assert all((c['event']['symbol'], c['event']['record_date']) != (symbol, date) for c in detail['claims'])
                applied.append(dict(identity=key(result), symbol=symbol, date=date, net_pnl_cny=result['net_pnl_cny'],
                                    remaining_interruption=result['first_interruption']))
                return result, proof

            with patch.object(engine, 'execute', execute), patch.object(engine, 'classify', classify):
                run_all(contract)

        with patch.object(base, 'run_all', run_affected):
            previous.run(protocol)
        immature = list(archive)
        assert len(immature) == 12 and all(row['ledger'] is None for row in immature)
    assert len(applied) == spec['expected_replays'] and reused + len(applied) + len(immature) == 8040
    output = ROOT / spec['report_directory'] / 'record_date_checks.json'
    write(output, dict(status='AUDITED_DATES_ONLY_ZERO_POSITION_REPLAY', checked_at=utcnow(),
          archived_cases_reused=reused, cases=applied, settled=sum(r['net_pnl_cny'] is not None for r in applied),
          qualified_win_rate=None))


if __name__ == '__main__':
    run(sys.argv[1])
