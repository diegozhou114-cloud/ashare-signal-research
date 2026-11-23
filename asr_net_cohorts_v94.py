"""Frozen H5 selections, independent 200k cash sleeves and physical settlement.

The reset at each signal is an experiment definition, not a continuous account.
Missing inputs, open positions and unsettled rights never become zero returns.
"""
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal
import gzip
from importlib.metadata import version
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from cash_settlement import ZERO, money, number
from holding_tax_v20 import validate_event
from physical_replay_v45 import PhysicalReplay
from run_asr_physical_v35 import FrozenFrames, json_value

MODELS = ['asr', 'ridge', 'asr_ranker_v58']
COSTS = [5, 10, 20]


def read(path):
    return json.loads(Path(path).read_text())


def clean(value):
    if isinstance(value, dict):
        return {k:clean(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if value is pd.NA or value is pd.NaT or isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, np.generic):
        return clean(value.item())
    return json_value(value)


def cash_event(review):
    """Map literal v92 facts; the legacy validator's supplement alias is derived."""
    event = review['primary_event']
    if (event['symbol'] != 'sh600637' or event['document_id'] != '1200058443'
            or event['full_component_vector_verified'] is not True):
        raise ValueError('Only the fully reviewed v92 pure-cash event is in scope')
    for proof in review['proofs'].values():
        text = (ROOT / proof['text_file']).read_text()
        if sha(ROOT / proof['text_file']) != proof['text_sha256'] or text[proof['start']:proof['end']] != proof['quote']:
            raise ValueError('Changed original source quote')
    if (event['record_date'], event['ex_date'], event['cash_pay_date_announced'],
            event['gross_cash_per_share'], event['net_cash_table_per_share'],
            event['bonus_per_share'], event['transfer_per_share']) != (
            '2014-07-23', '2014-07-24', '2014-07-24', '0.04', '0.038', '0', '0'):
        raise ValueError('Changed literal issuer terms')
    gross, initial = number(event['gross_cash_per_share']), number(event['net_cash_table_per_share'])
    supplement = gross * Decimal('.20') - (gross - initial)
    mapped = dict(event_id='v94_sh600637_2014-07-24', symbol=event['symbol'],
                  announcement_date='2014-07-17', record_date=event['record_date'], ex_date=event['ex_date'],
                  pay_date=event['cash_pay_date_announced'], cash_per_share=str(gross),
                  bonus_per_share='0', transfer_per_share='0', primary_verified=True,
                  primary_sha256=review['proofs']['terms']['source_sha256'], tax_conflict=False,
                  announced_net_cash_per_share=str(initial),
                  announced_short_supplement_per_old_share=str(supplement),
                  supplement_compatibility_alias_is_derived_not_literal=True,
                  supplement_derivation='gross*announced_short_total_tax_rate-(gross-announced_initial_net)',
                  actual_cash_credit_verified=False, actual_tax_debit_verified=False)
    return validate_event(mapped)


class BoundedFrames(FrozenFrames):
    """Reuse source checks/overlays; bound cached full histories to 96 stocks."""
    def __init__(self):
        super().__init__()
        self.cache = OrderedDict()

    def __getitem__(self, symbol):
        frame = super().__getitem__(symbol)
        self.cache.move_to_end(symbol)
        while len(self.cache) > 96:
            self.cache.popitem(last=False)
        return frame


def execute(sessions, scores, model, bps, frames, catalog, cash, mixed, observations):
    replay = PhysicalReplay(sessions, scores, model, bps, frames, catalog, cash, observations, mixed_events=mixed)
    summary, equity, orders, batches, candidates = replay.run()
    uncertain = []
    # The executor conservatively blocks a missing entry. That is not evidence
    # that an intended trade really stayed in cash, so its outcome stays null.
    for pick in replay.signals.itertuples():
        day = sessions[1]
        frame = frames[pick.symbol]
        if day not in frame.index:
            uncertain.append(dict(symbol=pick.symbol, reason='ENTRY_BAR_MISSING'))
        else:
            row = frame.loc[day]
            if pd.isna(row.get('is_suspended')) or pd.isna(row.get('is_st')) or pd.isna(row.get('candidate_interval')):
                uncertain.append(dict(symbol=pick.symbol, reason='ENTRY_STATUS_UNKNOWN'))
    missing_reasons = {'MISSING_CURRENT_BAR', 'MISSING_RAW_OPEN', 'MISSING_PREVIOUS_SESSION', 'MISSING_ADJUSTED_GAP'}
    if not orders.empty:
        uncertain += [dict(symbol=r.symbol, reason=r.reason) for r in orders.itertuples()
                      if r.reason in missing_reasons]
    position = sum(replay.ledger.quantities(replay.ledger.physical_lots).values())
    claims_open = any(not c['active'] or not c['paid'] or c['remaining_qty'] or c['locked_tax'] != c['tax_paid']
                      for c in replay.ledger.claims)
    reasons = []
    if summary['first_interruption'] is not None:
        reasons.append('ACCOUNT_INTERRUPTED')
    if uncertain:
        reasons.append('EXECUTION_INPUT_UNRESOLVED')
    if position:
        reasons.append('POSITION_NOT_LIQUIDATED_AT_SCHEDULED_H5_EXIT')
    if claims_open:
        reasons.append('DIVIDEND_OR_TAX_NOT_SETTLED')
    complete = not reasons and len(equity) == 7 and equity.state.eq('KNOWN_DIAGNOSTIC').all()
    pnl = money(replay.ledger.cash - Decimal('200000')) if complete else None
    result = dict(signal_date=str(sessions[0].date()), model=model, slippage_bps=bps,
                  state='RESOLVED_RESET_SLEEVE_SIMULATION' if complete else 'UNRESOLVED_RESET_SLEEVE',
                  net_pnl_cny=str(pnl) if pnl is not None else None,
                  net_return=float(pnl/Decimal('200000')) if pnl is not None else None,
                  sleeve_positive=(pnl > 0) if pnl is not None else None,
                  reasons=reasons, uncertain_execution_inputs=uncertain,
                  selected_count=len(replay.signals), opened_batches=summary['opened_batches'],
                  fills=summary['actual_fills'], end_physical_shares=position,
                  first_interruption=summary['first_interruption'], end_cash_cny=str(replay.ledger.cash),
                  event_claims=len(replay.ledger.claims), dividend_gross_cny=str(sum((c['gross'] for c in replay.ledger.claims), ZERO)),
                  dividend_upfront_withholding_cny=str(sum((c.get('upfront_tax', ZERO) for c in replay.ledger.claims), ZERO)),
                  tax_supplement_simulated_cny=str(sum((c['tax_paid'] for c in replay.ledger.claims), ZERO)))
    detail = dict(result=result, executor_summary=summary,
                  equity=equity.to_dict('records'), orders=orders.to_dict('records'),
                  batches=batches.to_dict('records'), candidates=candidates.to_dict('records'),
                  simulated_journal=replay.ledger.receipts, claims=replay.ledger.claims)
    return result, detail


def common_comparisons(results):
    rows, reports = pd.DataFrame(results), []
    for bps in COSTS:
        group = rows[rows.slippage_bps.eq(bps)]
        complete = group.pivot(index='signal_date', columns='model', values='net_return').reindex(columns=MODELS)
        common = complete.dropna()
        reports.append(dict(slippage_bps=bps, scheduled_cohorts=len(complete), common_resolved_cohorts=len(common),
                            unresolved_or_immature_cohorts=len(complete)-len(common),
                            complete_case_means_are_conditional_not_full_period=True,
                            conditional_mean_net_returns={m:float(common[m].mean()) if len(common) else None for m in MODELS},
                            conditional_positive_sleeve_frequencies={m:float(common[m].gt(0).mean()) if len(common) else None for m in MODELS},
                            conditional_mean_paired_differences={a+'__minus__'+b:float((common[a]-common[b]).mean()) if len(common) else None
                                                                 for a,b in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]},
                            full_period_mean_net_returns=None, continuous_account_return=None,
                            statistical_significance=None, qualified_win_rate=None))
    return reports


def run(protocol):
    spec = read(ROOT / protocol)
    commit = subprocess.check_output(['git','rev-parse','HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git','show',commit+':'+protocol], cwd=ROOT) != (ROOT/protocol).read_bytes():
        raise ValueError('Commit the new experiment before execution')
    for p, digest in spec['frozen_sha256'].items():
        if sha(ROOT/p) != digest:
            raise ValueError('Changed frozen input: '+p)
    if {n:version(n) for n in spec['versions']} != spec['versions'] or spec['models'] != MODELS or spec['cost_scenarios_bps'] != COSTS:
        raise ValueError('Changed runtime/model/cost contract')
    output, public = ROOT/spec['data_directory'], ROOT/spec['report_directory']
    if output.exists() or public.exists():
        raise FileExistsError('Experiment outputs are write-once')
    output.mkdir(parents=True); public.mkdir(parents=True)
    started = time.monotonic()
    results, error = [], None
    write_json(output/'started.json', dict(started_at=datetime.now(timezone.utc).isoformat(), registration_commit=commit))
    sessions = pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'], parse_dates=['date']).date)
    sessions = sessions[(sessions >= spec['start']) & (sessions <= spec['end'])]
    assert len(sessions) == 3350 and len(sessions[::5]) == 670
    scores = pd.read_parquet(ROOT/spec['scores'])
    groups = {d:g for d,g in scores.groupby('date')}
    catalog = pd.read_csv(ROOT/spec['catalog'])
    original = read(ROOT/spec['cash_events']); added = read(ROOT/spec['added_events'])
    cash = original + [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in added if e.get('literal_mixed_coefficients')]
    mapped = cash_event(read(ROOT/spec['new_cash_review']))
    assert (mapped['symbol'], mapped['ex_date']) not in {(e['symbol'],e['ex_date']) for e in cash+mixed}
    cash.append(mapped); write_json(output/'new_cash_event.json', mapped)
    factor = pd.read_csv(ROOT/spec['factor_observations'])
    frames = BoundedFrames()
    try:
        with (output/'cases.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
            for i in range(0, len(sessions), 5):
                anchor = sessions[i]
                if i+6 >= len(sessions):
                    for bps in COSTS:
                        for model in MODELS:
                            row = dict(signal_date=str(anchor.date()), model=model, slippage_bps=bps,
                                       state='IMMATURE_H5_AT_FROZEN_END', net_pnl_cny=None, net_return=None, sleeve_positive=None,
                                       reasons=['SCHEDULED_EXIT_BEYOND_SNAPSHOT'])
                            results.append(row)
                            stream.write((json.dumps(dict(result=row), allow_nan=False)+'\n').encode())
                    continue
                window = sessions[i:i+7]
                picks = groups.get(anchor, scores.iloc[:0])
                scoped_catalog = catalog[catalog.ex_date.between(str(window[0].date()),str(window[-1].date())) |
                                         catalog.record_date.between(str(window[0].date()),str(window[-1].date()))]
                scoped_factor = factor[factor.observed_date.between(str(window[0].date()),str(window[-1].date()))].to_dict('records')
                scoped_cash = [e for e in cash if str(window[0].date()) <= e['record_date'] <= str(window[-1].date())]
                scoped_mixed = [e for e in mixed if str(window[0].date()) <= e['record_date'] <= str(window[-1].date())]
                for bps in COSTS:
                    for model in MODELS:
                        row, detail = execute(window, picks, model, bps, frames, scoped_catalog,
                                              scoped_cash, scoped_mixed, scoped_factor)
                        results.append(row)
                        stream.write((json.dumps(clean(detail), allow_nan=False, separators=(',',':'))+'\n').encode())
                if i % 125 == 0:
                    print(json.dumps(dict(cohorts=i//5+1, cases=len(results), elapsed_seconds=time.monotonic()-started)), flush=True)
    except Exception as exc:
        error = dict(type=type(exc).__name__, error=str(exc))
        raise
    finally:
        write_json(public/'case_results.json', clean(results))
        comparisons = common_comparisons(results) if len(results) == 6030 else None
        write_json(public/'summary.json', dict(phase='v94-physical-reset-sleeves-all-cohorts', generated_at=datetime.now(timezone.utc).isoformat(),
                   registration_commit=commit, protocol_sha256=sha(ROOT/protocol), execution_error=error,
                   expected_cases=6030, completed_case_records=len(results), comparisons=comparisons,
                   elapsed_seconds=time.monotonic()-started, new_model_fits=0, external_http_requests=0,
                   old_continuous_account_replays_rerun=0, original_signals_changed=False,
                   capital_cny=200000, max_capital_fraction=1, top_k=20, holding_sessions=5,
                   independent_reset_sleeves=True, continuous_account=False, historical_results_already_observed=True,
                   historical_ST_PIT_complete=False, actual_broker_reconciled=False, qualified_win_rate=None,
                   whole_history_net_metrics=None, model_promoted=False,
                   output_sha256={str(p.relative_to(ROOT)):sha(p) for base in [output,public] for p in sorted(base.rglob('*')) if p.is_file()}))


if __name__ == '__main__':
    def prohibited(*args, **kwargs):
        raise AssertionError('The experiment is offline')
    with patch.object(socket.socket,'connect',prohibited), patch.object(socket.socket,'connect_ex',prohibited), patch.object(socket,'getaddrinfo',prohibited):
        run(sys.argv[1])
