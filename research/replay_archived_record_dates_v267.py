"""Recheck prior account interruptions using exact issuer record dates."""
import gzip
import json
import sys
from unittest.mock import patch

import replay_yangnong_record_date_v265 as established
import run_shanghai_cash_batch_v183 as engine
import verify_issuer_cash_v190 as auditor
from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write


def eligible_cases(spec, events):
    by_key = {(event['symbol'], event['ex_date']): event for event in events}
    eligible = {}
    for detail, parent, *_ in current_cases(spec):
        result = parent['result']
        stop = result.get('first_interruption')
        if not stop or stop['reason'] != 'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT':
            continue
        event = by_key.get((stop['symbol'], stop['ex_date']))
        if event is None or stop['record_date'] != event['record_date']:
            continue
        symbol, day = event['symbol'], event['record_date']
        close = next((row for row in detail['equity'] if row['date'] == day
                      and row['state'] == 'KNOWN_DIAGNOSTIC'), None)
        if close is not None and not close['physical_shares'].get(symbol) and not close['tax_shares'].get(symbol):
            eligible[key(result)] = event
    return eligible


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    proof = read(spec['source_terms'])
    assert proof['status'] == 'PASS_A_SHARE_PRIMARY_RECORD_DATES'
    events = proof['accepted_events']
    eligible = eligible_cases(spec, events)
    assert sorted(eligible) == sorted(map(tuple, spec['eligible_cases']))

    if action == 'replay':
        initial_run = engine.run

        def replay_registered(_):
            initial_execute = engine.execute

            def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
                event = eligible.get((sessions[0].date().isoformat(), model, bps))
                if event is not None:
                    target = catalog.symbol.eq(event['symbol']) & catalog.ex_date.eq(event['ex_date'])
                    assert target.sum() == 1
                    assert not any((r['symbol'], r['ex_date']) == (event['symbol'], event['ex_date']) for r in cash + mixed)
                    catalog = catalog.copy()
                    catalog.loc[target, 'record_date'] = event['record_date']
                    catalog.loc[target, 'record_date_primary_verified'] = True
                return initial_execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts)

            with patch.object(engine, 'execute', execute), patch.object(engine, 'new_events', return_value=events):
                initial_run(protocol)

        with patch.object(engine, 'run', replay_registered):
            established.run('replay', spec['established_replay'])
        return

    def save(target, value):
        if target.name == 'verification.json':
            value['status'] = 'PASS_REGISTERED_ZERO_POSITION_RECORD_DATE_REPLAY'
        write(target, value)

    with patch.object(auditor, 'write', save):
        auditor.run(protocol)
    checked = []
    with gzip.open(ROOT / spec['data_directory'] / 'cases.jsonl.gz', 'rt') as stream:
        details = {key(row['result']): row for row in map(json.loads, stream)}
    for prior, parent, *_ in current_cases(spec):
        identity = key(parent['result'])
        if identity not in eligible:
            assert identity not in details or details[identity]['original_economic_trace_unchanged']
            continue
        event = eligible[identity]
        replay = details[identity]
        after = replay['replay_detail']
        date, symbol = event['record_date'], event['symbol']
        for column in ('orders', 'equity', 'simulated_journal'):
            assert [row for row in prior[column] if row['date'] <= date] == [
                row for row in after[column] if row['date'] <= date
            ]
        assert all((row['event']['symbol'], row['event']['record_date']) != (symbol, date) for row in after['claims'])
        result = replay['result']
        checked.append(dict(identity=identity, symbol=symbol, record_date=date, net_pnl_cny=result['net_pnl_cny'],
                            remaining_interruption=result['first_interruption']))
    assert len(checked) == len(eligible)
    folder = ROOT / spec['audit_report_directory']
    write(folder / 'record_date_checks.json', dict(checked_at=utcnow(), audit_sha256=sha(folder / 'verification.json'),
         date_proof_sha256=sha(spec['source_terms']), cases=checked, qualified_win_rate=None))


if __name__ == '__main__':
    run(*sys.argv[1:])
