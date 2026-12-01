"""Re-audit immutable account artifacts when a registered revision only adds halt evidence."""
import argparse
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from research.replay_continuous_accounts import (
    BoundedFrames, COSTS, HORIZONS, MODELS, ROOT, committed, load_account, metrics,
    apply_source_evidence, opening_gaps, read, sha, write,
)


REPORT_FIELDS = {'registered_at', 'halt_audit', 'report', 'ledgers', 'frozen_sha256'}


def checked_plan(file):
    committed(file)
    plan = read(file)
    if plan['halt_audit'] not in plan['frozen_sha256']:
        raise ValueError('Halt evidence is missing from the registration')
    for name, digest in plan['frozen_sha256'].items():
        if sha(name) != digest:
            raise ValueError('Changed replay input: ' + name)
    return plan


def reaudit(original, revised):
    base, update = checked_plan(original), checked_plan(revised)
    if ({k: v for k, v in base.items() if k not in REPORT_FIELDS}
            != {k: v for k, v in update.items() if k not in REPORT_FIELDS}):
        raise ValueError('The two registrations change simulated trading or settlement')
    if any(update['frozen_sha256'].get(file) != digest
           for file, digest in base['frozen_sha256'].items()):
        raise ValueError('The revision must preserve the earlier frozen inputs')

    original_facts = read(base['halt_audit'])['facts']
    amended_facts = read(update['halt_audit'])['facts']
    if len(amended_facts) <= len(original_facts) or amended_facts[:len(original_facts)] != original_facts:
        raise ValueError('The revision must append halt facts')
    if len({f['fact_id'] for f in amended_facts}) != len(amended_facts):
        raise ValueError('Duplicate halt fact identifier')

    original_digest = sha(original)
    report = read(base['report'])
    if report['status'] != 'CONTINUOUS_ACCOUNT_HISTORICAL_DIAGNOSTIC' or report['protocol_sha256'] != original_digest:
        raise ValueError('Wrong original replay report')
    if report['fractional_allocation'] != base.get('fractional_allocation'):
        raise ValueError('Original fractional allocation differs from the registration')

    parent = read(base['parent'])
    shared = read(parent['v94_protocol'])
    rankings = read(parent['rolling_scores'])
    if sha(rankings['scores']) != rankings['scores_sha256']:
        raise ValueError('Changed ranking input')
    date_column = pd.read_csv(ROOT / shared['calendar'], usecols=['date']).date
    study_dates = date_column[date_column.between(shared['start'], shared['end'])].tolist()
    anchors = study_dates[::5]
    first = next(d for d in anchors if d >= base.get('start', shared['start']))
    dates = study_dates[study_dates.index(first):]
    if report['historical_start'] != dates[0] or report['historical_end'] != dates[-1]:
        raise ValueError('Original calendar bounds differ from the registration')

    market = SimpleNamespace(sessions=pd.DatetimeIndex(dates), frames=BoundedFrames())
    inherited = read(parent['pause_bindings'])['facts']
    if base.get('source_evidence'):
        catalog = pd.read_csv(ROOT / parent['catalog'])
        _, additional_facts = apply_source_evidence(
            catalog, base['source_evidence'], market.sessions, market.frames)
        inherited = inherited + additional_facts
    before_facts = inherited + original_facts
    after_facts = inherited + amended_facts

    accounts, equity = {}, {}
    for horizon, bps, model in product(HORIZONS, COSTS, MODELS):
        name = f'h{horizon}__{bps}bps__{model}'
        folder = ROOT / base['ledgers'] / name
        original_summary, _ = load_account(folder, original_digest, dates, model, horizon, bps)
        recorded = report['accounts'][name]
        if original_summary != {k: v for k, v in recorded.items() if k != 'matched_prefix_metrics'}:
            raise ValueError('Original report and checkpoint disagree: ' + name)

        orders = pd.read_parquet(folder / 'orders.parquet', columns=['date', 'symbol', 'side', 'reason'])
        before = opening_gaps(market, orders, before_facts)
        after = opening_gaps(market, orders, after_facts)
        if len(before) != recorded['unverified_opening_count'] or (before[0] if before else None) != recorded['first_unverified_opening']:
            raise ValueError('Could not reproduce the original gap audit: ' + name)
        snapshots = pd.read_parquet(folder / 'equity.parquet', columns=['date', 'state', 'nav_cny'])
        stops = [after[0]['date']] if after else []
        if recorded['first_account_interruption']:
            stops.append(recorded['first_account_interruption']['date'])
        known = snapshots[snapshots.date.lt(min(stops))] if stops else snapshots
        if not known.state.eq('KNOWN_DIAGNOSTIC').all():
            raise ValueError('Revised report would extend beyond the verified cash ledger')
        last = known.date.iloc[-1] if len(known) else None
        equity[name] = known
        accounts[name] = dict(
            last_complete_session=last, complete_sessions=len(known),
            first_unverified_opening=after[0] if after else None,
            unverified_opening_count=len(after), explained_openings=len(before)-len(after),
            prefix_metrics=metrics(known, last) if last else None)

    if set(accounts) != set(report['accounts']):
        raise ValueError('Original report has a different scenario set')
    ends = [case['last_complete_session'] for case in accounts.values()]
    common = min(ends) if all(ends) else None
    for name, case in accounts.items():
        case['matched_prefix_metrics'] = metrics(equity[name], common) if common else None
    return dict(status='HISTORICAL_HALT_EVIDENCE_REAUDIT', original_protocol=str(original),
                original_protocol_sha256=original_digest, original_report=base['report'],
                original_report_sha256=sha(base['report']), revised_protocol=str(revised),
                revised_protocol_sha256=sha(revised), historical_start=dates[0],
                latest_common_complete_session=common, added_halt_facts=len(amended_facts)-len(original_facts),
                checked_account_artifacts=5*len(accounts), accounts=accounts,
                qualified_win_rate=None, historical_pit_complete=False, broker_reconciled=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('original')
    parser.add_argument('revised')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = reaudit(args.original, args.revised)
    write(args.output, result)
    print(result['status'], result['latest_common_complete_session'], flush=True)
