"""Collect and settle the scheduled prospective opening cohorts for one date."""
import argparse
from datetime import datetime, time
from subprocess import CalledProcessError

from asr_forward_akshare_v80 import target_window
from asr_forward_v53 import LOCAL, current_session
from asr_four_model_statistics_v90 import scheduled_dates
from asr_quote_eval_v81 import stamp
from asr_signal_audit_v87 import committed, path, read, sha
from calendar_v3 import previous_session, sessions_2026
from research.audit_public_opening_pair import run as audit_opening
from research.audit_public_paper_ledger import run as audit_ledger
from research.collect_public_market_snapshot import collect as collect_market
from research.collect_public_tencent_openings import collect as collect_tencent
from research.collect_prospective_ex_dates import capture as capture_ex_dates
from research.finish_public_forward_exits import commit, save_spec
from research.prospective_net_account_progress import run as record_progress, seal_clock
from research.replay_audited_open_pair import public_actions, run as replay


def contract_root(day):
    return f'research/asr_daily_contracts/{day}'


def afterclose_report_root(day):
    return f'reports_v3/asr_forward_afterclose/{day}'


def close_inputs(day):
    audit = f'reports_v3/asr_batch_current/{day}/audit/verification.json'
    contract = f'{contract_root(day)}/four_model_public_capture_audit.json'
    committed(audit)
    committed(contract)
    receipt, spec = read(audit), read(contract)
    assert receipt['day'] == spec['day'] == day
    assert receipt['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and not receipt['unknown']
    assert receipt['benchmark_sessions'][-1] == day
    manifest = spec['capture_directory']+'/manifest.json'
    inventory = str(path(audit).with_name('source_hashes.json'))
    assert sha(inventory) == receipt['source_hashes_sha256']
    assert sha(manifest) == read(inventory)[manifest]
    assert sha(receipt['current_universe']) == receipt['current_universe_sha256']
    return audit, inventory, manifest, contract


def due_windows(settings, sessions):
    dates = scheduled_dates(sessions, dict(anchor=settings['fixed_first_signal_date'],
        cohort_spacing_benchmark_sessions=settings['independent_cohort_spacing_benchmark_sessions']))
    horizons = sorted({settings['primary_hold_sessions'], *settings['secondary_hold_sessions']})
    for day in dates:
        for horizon in horizons:
            window = target_window(day, sessions, horizon)
            if window['exit_date'] == sessions[-1]:
                yield day, window


def plan(protocol, prior_day, day):
    committed(protocol)
    settings = read(protocol)
    for file, digest in settings['frozen_sha256'].items():
        assert sha(file) == digest, file
    previous, inventory, manifest, contract = close_inputs(prior_day)
    days = read(previous)['benchmark_sessions']
    extension = sessions_2026(prior_day, day).strftime('%Y-%m-%d').tolist()
    assert len(extension) > 1 and extension[0] == prior_day and extension[-1] == day
    cohorts = []
    for signal_day, window in due_windows(settings, days + extension[1:]):
        signal = f'reports_v3/asr_batch_current/{signal_day}/audit/verification.json'
        committed(signal)
        sealed = read(signal)
        assert sealed['day'] == signal_day and sealed['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS'
        sealed_at = seal_clock(signal)
        assert stamp(settings['registered_at']) <= stamp(sealed['generated_at']) <= sealed_at
        assert sealed_at < stamp(window['entry_date']+'T09:30:00+08:00')
        cohorts.append(dict(signal=signal, hold_sessions=window['horizon_sessions']))
    return dict(day=day, previous_audit=previous, prior_inventory=inventory,
                prior_manifest=manifest, prior_capture_contract=contract, cohorts=cohorts)


def current_capture(base, receipt_name, ready):
    root = candidate = path(base)
    attempt = 1
    while candidate.exists():
        receipt = candidate / receipt_name
        if receipt.is_file() and ready(read(receipt)):
            break
        attempt += 1
        candidate = root.with_name(f'{root.name}_{attempt}')
    return str(candidate), attempt


def collect(protocol, day):
    now = datetime.now(LOCAL)
    assert now.date().isoformat() == day and time(9,30) < now.time() < time(15)
    previous_day = previous_session(day).date().isoformat()
    values = plan(protocol, previous_day, day)
    if not values['cohorts']:
        print(day, 'has no scheduled prospective exit', flush=True)
        return
    contracts = contract_root(day)
    source_root = f'data_research/asr_forward_opening/{day}/prospective'
    output = f'reports_v3/asr_forward_opening/{day}/prospective_open_pair.json'
    def tencent_ready(result):
        return result['day'] == day and result['active_benchmark'] and not result['bad_batches']

    def sina_ready(result):
        return result['day'] == day and result['ok']

    tencent_dir, attempt = current_capture(source_root+'/tencent', 'result.json', tencent_ready)
    suffix = '' if attempt == 1 else f'_{attempt}'
    tencent = f'{contracts}/prospective_tencent_opening{suffix}.json'
    market_dir, _ = current_capture(source_root+'/market_snapshot', 'sina/result.json', sina_ready)
    sina = market_dir+'/sina'
    prior = values['previous_audit']
    sources = [protocol, prior, values['prior_inventory'], values['prior_manifest'],
               values['prior_capture_contract'], *[row['signal'] for row in values['cohorts']]]
    path(tencent).parent.mkdir(parents=True, exist_ok=True)
    register_once(tencent, dict(day=day, previous_audit=prior, data_directory=tencent_dir),
              [*sources, 'research/collect_public_tencent_openings.py'], f'Register {day} prospective opening quotes')
    if not path(tencent_dir+'/result.json').is_file():
        collect_tencent(tencent)
    if not tencent_ready(read(tencent_dir+'/result.json')):
        raise ValueError('Tencent opening capture is incomplete')
    if not path(sina+'/result.json').is_file():
        collect_market(path(sina).parent, ('sina',))
    if not path(sina+'/result.json').is_file() or not sina_ready(read(sina+'/result.json')):
        raise ValueError('Sina opening capture is incomplete')
    opening = f'{contracts}/prospective_open_pair_audit.json'
    register_once(opening, dict(day=day, tencent_protocol=tencent, sina=sina, prior_audit=prior,
                           prior_inventory=values['prior_inventory'], prior_manifest=values['prior_manifest'],
                           cohorts=values['cohorts'], report=output),
              [*sources, tencent, sina+'/result.json', 'research/audit_public_opening_pair.py'],
              f'Register {day} prospective opening audit')
    if not path(output).exists():
        audit_opening(opening)
    assert read(output)['protocol_sha256'] == sha(opening)
    commit_files(output)


def register_once(file, values, sources, message):
    if path(file).is_file():
        committed(file)
        saved = read(file)
        assert {key: saved[key] for key in values} == values
        assert saved['frozen_sha256'] == {source: sha(source) for source in sources}
        return
    save_spec(file, values, sources, message)


def finish(protocol, day):
    audit, _, manifest, close_contract = close_inputs(day)
    sessions = read(audit)['benchmark_sessions']
    planned = plan(protocol, sessions[-2], day)
    assert read(planned['previous_audit'])['benchmark_sessions'] == sessions[:-1]
    if planned['cohorts']:
        settle(protocol, day, audit, manifest, close_contract, sessions, planned)

    accounting = [str(file) for file in sorted(path('research/asr_daily_contracts').glob(
        '*/prospective_open_pair_accounting.json')) if file.parent.name <= day
        and path(read(file)['report']).is_file()]
    output = afterclose_report_root(day)+'/prospective_net_progress.json'
    if not path(output).exists():
        record_progress(protocol, audit, accounting, output)
    commit_files(output)


def commit_files(*files):
    """Retain already sealed stages when continuing a partially completed run."""
    uncommitted = []
    for file in files:
        try:
            committed(file)
        except CalledProcessError:
            uncommitted.append(path(file))
    if uncommitted:
        commit(uncommitted, 'Seal prospective opening evidence locally')


def settle(protocol, day, audit, manifest, close_contract, sessions, planned):
    contracts = contract_root(day)
    opening = f'{contracts}/prospective_open_pair_audit.json'
    committed(opening)
    collection = read(opening)
    observed = collection['report']
    committed(observed)
    intraday = read(observed)
    assert intraday['protocol_sha256'] == sha(opening)
    assert collection['cohorts'] == planned['cohorts'] and planned['cohorts']
    for name in ('prior_inventory','prior_manifest'):
        assert collection[name] == planned[name]
    assert collection['prior_audit'] == planned['previous_audit']
    settings = read(protocol)
    expected = {(signal_day, window['horizon_sessions']): window
                for signal_day, window in due_windows(settings, sessions)}
    observed_windows = {(r['signal_day'], r['window']['horizon_sessions']): r['window']
                        for r in intraday['cohorts']}
    assert observed_windows == expected and len(observed_windows) == len(intraday['cohorts'])

    entry_rosters, halt_audits, signals = {}, {}, {}
    for item in planned['cohorts']:
        signal = read(item['signal'])
        window = expected[signal['day'],item['hold_sessions']]
        entry = window['entry_date']
        signals[signal['day']] = item['signal']
        entry_audit, *_ = close_inputs(entry)
        entry_rosters[entry] = read(entry_audit)['current_universe']
        for interior in sessions[sessions.index(entry)+1:-1]:
            halt_audit, *_ = close_inputs(interior)
            halt_audits[interior] = halt_audit
    earliest_entry = min(entry_rosters)
    index_root = f'data_research/asr_forward_afterclose/{day}/public_ex_date_index'
    wire, receipt = index_root+'/wire.json', index_root+'/receipt.json'
    source_files = []
    if path(wire).is_file() and path(receipt).is_file():
        public_actions(wire, receipt, earliest_entry, day)
    else:
        paged = index_root+'_paged'
        fetch = not path(paged+'/receipt.json').exists()
        if fetch:
            current_session(day, datetime.now(LOCAL))
        wire, receipt, source_files = capture_ex_dates(earliest_entry, day, paged, fetch=fetch)
    reports = afterclose_report_root(day)
    out = reports+'/prospective_open_pair_paper.json'
    paper = f'{contracts}/prospective_open_pair_paper.json'
    values = dict(intraday_audit=observed,intraday_protocol=opening,exit_manifest=manifest,exit_audit=audit,
                  prior_manifest=planned['prior_manifest'],prior_audit=planned['previous_audit'],
                  actions_wire=wire,actions_receipt=receipt,entry_universes=entry_rosters,
                  interior_halt_audits=halt_audits,signals=signals,report=out)
    register_once(paper, values,
              [protocol, opening, observed, audit, manifest, close_contract, planned['previous_audit'],
               planned['prior_manifest'], wire, receipt, *source_files, *entry_rosters.values(), *halt_audits.values(),
               *signals.values(), 'research/replay_audited_open_pair.py'],
              f'Register {day} prospective paper execution')
    if not path(out).exists():
        replay(paper)
    assert read(out)['protocol_sha256'] == sha(paper)
    accounting = f'{contracts}/prospective_open_pair_accounting.json'
    report = reports+'/prospective_open_pair_accounting.json'
    register_once(accounting, dict(paper_ledger=out,paper_protocol=paper,report=report),
              [out,paper,'research/audit_public_paper_ledger.py'], f'Register {day} prospective accounting audit')
    if not path(report).exists():
        audit_ledger(accounting)
    assert read(report)['protocol_sha256'] == sha(accounting)
    commit_files(out,report)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=('plan','collect','finish'))
    cli.add_argument('protocol')
    cli.add_argument('day')
    cli.add_argument('--prior-day', help='Sealed date to forecast from in plan mode')
    args = cli.parse_args()
    if args.action == 'plan':
        prior = args.prior_day or previous_session(args.day).date().isoformat()
        for cohort in plan(args.protocol, prior, args.day)['cohorts']:
            print(args.day, cohort)
    else:
        {'collect':collect,'finish':finish}[args.action](args.protocol,args.day)
