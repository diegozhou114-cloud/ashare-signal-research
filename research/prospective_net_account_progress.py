"""Track the actual benchmark schedule and matching audited net paper outcomes."""
import argparse
from decimal import Decimal
import subprocess

from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_akshare_v80 import target_window
from asr_four_model_statistics_v90 import scheduled_dates
from asr_quote_eval_v81 import stamp
from asr_signal_audit_v87 import committed, path, read, sha
from research.advance_prospective_paper_exits import verified_continuation
from research.audit_public_paper_cash import audit_cash_overlay
from research.sealed_audit_inputs import check_sealed_inputs
from run_cash_conservation_v139 import ROOT, write


def seal_clock(file):
    return stamp(subprocess.check_output(['git','log','--diff-filter=A','-1','--format=%cI','--',file],
                                         cwd=ROOT,text=True).strip())


def load_net_observation(audit_protocol, settings, cash_protocol=None, continuation=None):
    committed(audit_protocol)
    spec = read(audit_protocol)
    check_sealed_inputs(spec['report'], spec['frozen_sha256'])
    audit = read(spec['report'])
    assert audit['status'] == 'PASS_INDEPENDENT_OPENING_PAPER_ACCOUNTING'
    assert audit['protocol_sha256'] == sha(audit_protocol)
    ledger = read(spec['paper_ledger'])
    paper = read(spec['paper_protocol'])
    assert ledger['protocol_sha256'] == sha(spec['paper_protocol'])
    assert ledger['principal_cny'] == settings['initial_cash_cny']
    if continuation is not None:
        if cash_protocol is not None:
            carried_cash = read(continuation).get('cash_overlay')
            assert carried_cash is not None and path(carried_cash) == path(cash_protocol)
        ledger = verified_continuation(continuation, audit_protocol)
    elif cash_protocol is not None:
        ledger, _ = audit_cash_overlay(cash_protocol, spec)
    close = read(paper['exit_audit'])
    assert close['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
    result = {}
    for cohort, proof in zip(ledger['cohorts'],audit['outcomes'],strict=True):
        signal_day, window = cohort['signal_day'], cohort['window']
        if signal_day < settings['fixed_first_signal_date']:
            continue
        assert proof['signal_day'] == signal_day and proof['window'] == window
        horizon = window['horizon_sessions']
        assert target_window(signal_day, close['benchmark_sessions'], horizon) == window
        signal_file = paper['signals'][signal_day]
        committed(signal_file)
        signal = read(signal_file)
        assert signal['day'] == signal_day and signal['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
        assert (stamp(settings['registered_at']) <= stamp(signal['generated_at']) <= seal_clock(signal_file)
                < stamp(window['entry_date']+'T09:30:00+08:00'))
        assert set(cohort['scenario_results']) == set(settings['models'])
        costs = settings['one_way_slippage_bps']
        for scenarios in cohort['scenario_results'].values():
            assert [row['slippage_bps'] for row in scenarios] == costs
        cost = costs.index(settings['primary_slippage_bps'])
        per_model = {name: rows[cost] for name, rows in cohort['scenario_results'].items()}
        identity = signal_day, horizon
        assert identity not in result
        result[identity] = {
            'net_pnl_cny': {name: row['net_pnl_cny'] for name, row in per_model.items()},
            'unresolved': {name: len(row['unresolved']) for name, row in per_model.items()},
            'unresolved_close_mark_cny': {
                name: row.get('unresolved_close_mark_cny') for name, row in per_model.items()
            },
        }
    return result


def summarize(settings, calendar, observations):
    anchor = settings['fixed_first_signal_date']
    schedule = scheduled_dates(calendar, dict(anchor=anchor,
        cohort_spacing_benchmark_sessions=settings['independent_cohort_spacing_benchmark_sessions']))
    observed = len(calendar) - calendar.index(anchor) if schedule else 0
    principal = Decimal(settings['initial_cash_cny'])
    left, right = settings['comparison']['primary_contrast']
    by_horizon = {}
    for horizon in [settings['primary_hold_sessions'],*settings['secondary_hold_sessions']]:
        rows = []
        for day in schedule:
            window = target_window(day,calendar,horizon)
            receipt = observations.get((day,horizon))
            state = window['status']
            if state == 'QUOTE_WINDOW_OBSERVED':
                if receipt is None:
                    state = 'AWAITING_INDEPENDENT_NET_AUDIT'
                else:
                    complete = all(value is not None for value in receipt['net_pnl_cny'].values())
                    state = 'FULLY_SETTLED' if complete else 'OPEN_OR_UNRECONCILED_POSITIONS'
            rows.append(dict(signal_day=day,window=window,status=state,outcome=receipt))
        mature = [row for row in rows if row['window']['exit_date']]
        paired = [row['outcome']['net_pnl_cny'] for row in mature if row['status']=='FULLY_SETTLED']
        differences = [(Decimal(item[left])-Decimal(item[right]))/principal for item in paired]
        signs = [int(Decimal(item[left])>0)-int(Decimal(item[right])>0) for item in paired]
        observed_cases = [row for row in mature if row['outcome'] is not None]
        risk = {}
        for model in settings['models']:
            settled = [(Decimal(row['outcome']['net_pnl_cny'][model]), row['signal_day']) for row in observed_cases
                       if row['outcome']['net_pnl_cny'][model] is not None]
            pending = [row for row in observed_cases if row['outcome']['unresolved'][model] > 0]
            marks = [Decimal(value) for row in pending
                     if (value := row['outcome'].get('unresolved_close_mark_cny', {}).get(model)) is not None]
            worst = min(settled, default=None)
            risk[model] = dict(
                settled_cohorts=len(settled),
                worst_cohort=None if worst is None else dict(signal_day=worst[1],net_pnl_cny=str(worst[0])),
                pending_cohorts=len(pending),
                pending_cohorts_with_close_mark=len(marks),
                largest_pending_cohort_close_mark_cny=str(max(marks)) if marks else None,
            )
        paired_model_metrics = {}
        for model in settings['models']:
            profits = [Decimal(outcome[model]) for outcome in paired]
            wins = sum(value > 0 for value in profits)
            known = [Decimal(row['outcome']['net_pnl_cny'][model]) for row in observed_cases
                     if row['outcome']['net_pnl_cny'][model] is not None]
            known_wins = sum(value > 0 for value in known)
            paired_model_metrics[model] = dict(
                settled_cohorts=len(profits),
                positive_cohorts=wins,
                positive_frequency=wins / len(profits) if profits else None,
                mean_net_return=float(sum(profits) / (principal * len(profits))) if profits else None,
                mature_known_cohorts=len(known),
                mature_positive_frequency_bounds=[
                    known_wins / len(mature),
                    (known_wins + len(mature) - len(known)) / len(mature),
                ] if mature else None,
            )
        by_horizon[str(horizon)] = dict(rows=rows,mature=len(mature),fully_settled=len(paired),
            paired_model_metrics=paired_model_metrics,
            risk_diagnostics=risk,
            paired_mean_net_difference=float(sum(differences)/len(paired)) if paired else None,
            paired_positive_frequency_difference=sum(signs)/len(paired) if paired else None,
            missing_outcome_bounds=[
                (sum(signs)-len(mature)+len(paired))/len(mature),
                (sum(signs)+len(mature)-len(paired))/len(mature)] if mature else None)
    return dict(anchor=anchor,as_of=calendar[-1],scheduled_signal_days=schedule,
        observed_benchmark_sessions=observed,minimum_sessions=settings['minimum_observed_benchmark_sessions'],
        minimum_session_gate_passed=observed>=settings['minimum_observed_benchmark_sessions'],
        horizons=by_horizon,qualified_win_rate=None)


def run(protocol, closing_audit, accounting, output, cash_overlays=(), exit_continuations=()):
    committed(protocol)
    committed(closing_audit)
    settings, close = read(protocol), read(closing_audit)
    for file, digest in settings['frozen_sha256'].items():
        assert sha(file) == digest, file
    assert close['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
    sessions = close['benchmark_sessions']
    assert close['day'] == sessions[-1]
    overlays, cash_reports = {}, {}
    for file in cash_overlays:
        overlay = read(file)
        ledger_file = overlay['opening_ledger']
        assert ledger_file not in overlays, 'Duplicate cash overlay for an opening ledger'
        overlays[ledger_file] = file
        cash_reports[overlay['report']] = sha(overlay['report'])
    continuations, exit_reports = {}, {}
    for file in exit_continuations:
        contract = read(file)
        key = path(contract['opening_accounting'])
        assert key not in continuations, 'Duplicate continuation for an opening ledger'
        carried = read(contract['report'])
        assert carried['last_exit_attempt'] in sessions
        continuations[key] = file
        exit_reports[contract['report']] = sha(contract['report'])
    seen = {}
    for file in accounting:
        ledger_file = read(file)['paper_ledger']
        new = load_net_observation(file, settings, overlays.pop(ledger_file, None), continuations.pop(path(file), None))
        assert not set(seen).intersection(new)
        seen.update(new)
    assert not overlays, 'Cash overlay requires its independent opening accounting'
    assert not continuations, 'Exit continuation requires its independent opening accounting'
    result = summarize(settings,sessions,seen)
    target = path(output)
    target.parent.mkdir(parents=True,exist_ok=True)
    write(target,dict(result,checked_at=utcnow(),net_protocol_sha256=sha(protocol),
                      closing_audit_sha256=sha(closing_audit),accounting_sha256={f:sha(f) for f in accounting},
                      cash_overlay_sha256={f:sha(f) for f in cash_overlays},
                      cash_settlement_sha256=cash_reports,
                      exit_continuation_sha256={f:sha(f) for f in exit_continuations},
                      exit_ledger_sha256=exit_reports))
    print(target, result['observed_benchmark_sessions'], '/', result['minimum_sessions'], flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('--closing-audit',required=True)
    cli.add_argument('--accounting',action='append',default=[])
    cli.add_argument('--cash-overlay',action='append',default=[],help='Cash settlement protocol for a supplied opening ledger')
    cli.add_argument('--exit-continuation',action='append',default=[],help='Latest verified continuation for a supplied opening ledger')
    cli.add_argument('--output',required=True)
    args = cli.parse_args()
    run(args.protocol,args.closing_audit,args.accounting,args.output,args.cash_overlay,args.exit_continuation)
