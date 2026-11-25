"""Settle paper opening scenarios from intraday source pairs and audited closing data."""
from collections import Counter
from decimal import Decimal
import re
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed, path, read, sha
from cash_settlement import money, number
from research.audit_public_opening_pair import tencent_prices
from research.evaluate_public_opening_snapshot import openings
from research.paper_replay_verified_h3 import public_tables, simulate
from run_cash_conservation_v139 import write


def verified_halts(spec, file, day):
    assert file in spec['frozen_sha256'] and sha(file) == spec['frozen_sha256'][file]
    committed(file)
    proof = read(file)
    assert proof['day'] == day and proof['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and not proof['unknown']
    return set(proof['excluded_whole_day_halts'])


def entry_halts(spec, entry):
    file = spec.get('entry_halt_audits', {}).get(entry)
    return verified_halts(spec, file, entry) if file else set()


def prior_halts(spec, day):
    return verified_halts(spec, spec['prior_audit'], day) if 'entry_halt_audits' in spec else set()


def public_actions(wire, receipt_file, first_day, last_day):
    receipt, payload = read(receipt_file), read(wire)
    assert receipt['sha256'] == sha(wire)
    params = receipt['params']
    bounds = re.fullmatch(r"\(EX_DIVIDEND_DATE>='(\d{4}-\d{2}-\d{2})'\)"
                          r"\(EX_DIVIDEND_DATE<='(\d{4}-\d{2}-\d{2})'\)", params['filter'])
    assert bounds and bounds[1] <= first_day <= last_day <= bounds[2]
    assert params['reportName'] == 'RPT_SHAREBONUS_DET'
    result = payload['result']
    assert payload['success'] and result['pages'] == 1 and result['count'] == len(result['data']) == receipt['rows']
    return {row['SECURITY_CODE'] for row in result['data']
            if first_day < row['EX_DIVIDEND_DATE'][:10] <= last_day}


def replay(spec, cohort, quotes, sessions, previous_tables, today_tables):
    window = cohort['window']
    entry, exit_day = window['entry_date'], window['exit_date']
    before_entry = sessions[sessions.index(entry)-1]
    before_exit = sessions[sessions.index(exit_day)-1]
    assert before_entry == cohort['signal_day']
    assert sessions.index(exit_day) - sessions.index(entry) == window['horizon_sessions']
    held_days = sessions[sessions.index(entry):sessions.index(exit_day)+1]
    dates = list(dict.fromkeys([before_entry, entry, before_exit, exit_day]))
    action_codes = public_actions(spec['actions_wire'], spec['actions_receipt'], entry, exit_day)
    close = read(spec['exit_audit'])
    entry_roster = {row['symbol']: row for row in read(spec['entry_universes'][entry])}
    exit_roster = {row['symbol']: row for row in read(close['current_universe'])}
    signal = read(spec['signals'][cohort['signal_day']])
    picks, frames, actions = {}, {}, {}
    for model in MODELS:
        ranking = signal['rankings'][model]
        file = path(ranking['file'])
        committed(ranking['file'])
        assert sha(file) == ranking['sha256']
        table = pd.read_parquet(file) if file.suffix == '.parquet' else pd.read_csv(file)
        picks[model] = table.symbol.head(20).tolist()
        assert len(set(picks[model])) == 20
    securities = set().union(*map(set, picks.values()))
    unbought = securities.intersection(entry_halts(spec, entry))
    halted = securities.intersection(close['excluded_whole_day_halts'])
    prior_halted = securities.intersection(prior_halts(spec, before_exit))
    assert len(securities - halted - unbought - prior_halted) == cohort['coverage']['matched']
    if prior_halted - unbought:
        entries = public_tables(spec['entry_manifests'][entry], spec['entry_halt_audits'][entry])
    for symbol in securities:
        if symbol in unbought:
            frames[symbol] = pd.DataFrame({'is_suspended':[True]},index=pd.DatetimeIndex([entry]))
            actions[symbol] = False
            continue
        was_halted = symbol in prior_halted
        older = entries(symbol) if was_halted else previous_tables(symbol)
        exit_halted = symbol in halted
        current = older if exit_halted else today_tables(symbol)
        history = [day for day in dates[:-1] if not (was_halted and day == before_exit)]
        assert set(history).issubset(current.index) and set(history).issubset(older.index)
        only_entry_prices = exit_halted and was_halted
        missing_interior = [] if only_entry_prices else [day for day in held_days[:-1] if day not in current.index]
        for day in missing_interior:
            halt_audit = spec['interior_halt_audits'][day]
            assert halt_audit in spec['frozen_sha256']
            committed(halt_audit)
            proof = read(halt_audit)
            assert proof['day'] == day and proof['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
            assert symbol in proof['excluded_whole_day_halts']
        for day in history:
            old, new = older.loc[day], current.loc[day]
            assert (old.raw_open, old.raw_close, old.adjust_factor) == (new.raw_open, new.raw_close, new.adjust_factor)
        code = symbol[2:]
        if exit_halted:
            assert exit_day not in current.index and all(code not in source for source in quotes)
        elif not was_halted:
            observed = number(current.at[exit_day, 'raw_open'])
            assert observed == quotes[0][code] == quotes[1][code]
        prices = current.reindex(dates)
        if was_halted:
            prices.loc[before_exit, ['close','amount']] = float('nan')
        prices.index = pd.DatetimeIndex(dates)
        prices['is_suspended'] = False
        prices.loc[pd.Timestamp(exit_day), 'is_suspended'] = exit_halted
        prices['is_st'] = False
        prices['candidate_interval'] = True
        for day, roster in ((entry, entry_roster), (exit_day, exit_roster)):
            state = roster[symbol]
            prices.loc[pd.Timestamp(day), 'is_st'] = state['reason'] is not None or state['provider_risk_member']
        frames[symbol] = prices
        # The ex-date index still covers corporate actions during verified halts.
        observed_days = [entry] if only_entry_prices else held_days[:-1] if exit_halted else held_days
        factors = current.loc[[day for day in observed_days if day not in missing_interior], 'adjust_factor']
        assert factors.notna().all()
        actions[symbol] = symbol[2:] in action_codes or factors.ne(current.at[entry, 'adjust_factor']).any()
    trade_days = pd.DatetimeIndex([before_entry, entry, before_exit, exit_day])
    results = {model:[simulate(group, frames, actions, trade_days, bps) for bps in (5,10,20)]
               for model, group in picks.items()}
    for group in results.values():
        for r in group:
            if any(item['symbol'] in halted for item in r['unresolved']):
                r['unresolved_close_mark_cny'] = None
                continue
            marked = sum((money(number(frames[item['symbol']].at[pd.Timestamp(exit_day), 'raw_close']) * item['shares'])
                          for item in r['unresolved']), Decimal(0))
            r['unresolved_close_mark_cny'] = str(marked)
    return dict(signal_day=cohort['signal_day'], window=window, modeled_symbols=len(securities),
                factor_or_action_flags=sum(bool(v) for v in actions.values()), scenario_results=results)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    intraday = read(spec['intraday_audit'])
    exit_audit = read(spec['exit_audit'])
    sessions = exit_audit['benchmark_sessions']
    assert exit_audit['day'] == intraday['day'] == sessions[-1] and not exit_audit['unknown']
    collection = read(spec['intraday_protocol'])
    assert intraday['protocol_sha256'] == sha(spec['intraday_protocol'])
    tencent, _ = tencent_prices(collection['tencent_protocol'])
    sina, _ = openings('sina', collection['sina'], intraday['day'])
    prior = public_tables(spec['prior_manifest'], spec['prior_audit'])
    current = public_tables(spec['exit_manifest'], spec['exit_audit'])
    cohorts = [replay(spec, row, (tencent,sina), sessions, prior, current) for row in intraday['cohorts']]
    target = path(spec['report'])
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(status='AUDITED_OPEN_PAIR_PAPER_SCENARIOS', checked_at=utcnow(),
        protocol_sha256=sha(protocol), principal_cny=200000, actual_broker_reconciled=False,
        risk_evidence='DAY_CLOSE_SCREENING', qualified_win_rate=None, cohorts=cohorts))
    print([{model: [(r['slippage_bps'],r['net_pnl_cny'],len(r['unresolved'])) for r in rows]
            for model,rows in cohort['scenario_results'].items()} for cohort in cohorts])


if __name__ == '__main__':
    run(sys.argv[1])
