"""Run the four frozen rankings through one identical historical settlement path."""
from collections import Counter
import gzip
import json
import socket
import sys
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_net_cohorts_v94 import BoundedFrames, COSTS, cash_event
from asr_signal_audit_v87 import committed
import replay_china_medicine_bonus_v246 as stock
from replay_stock_dividend_exit_v247 import StockDividendExitReplay, huatai
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import ROOT, read, sha, write

engine = stock.prior.replay


def comparison(rows):
    result = []
    rows = pd.DataFrame(rows)
    for bps in COSTS:
        subset = rows[rows.slippage_bps.eq(bps)]
        all_dates = subset.pivot(index='signal_date', columns='model', values='net_return').reindex(columns=MODELS)
        known = all_dates.dropna()
        result.append(dict(slippage_bps=bps, scheduled=len(all_dates), common_resolved=len(known),
                           resolved_by_model=all_dates.notna().sum().to_dict(),
                           mean_net_return={m: float(known[m].mean()) if len(known) else None for m in MODELS},
                           positive_frequency={m: float(known[m].gt(0).mean()) if len(known) else None for m in MODELS},
                           ablation_minus_baseline={m: float((known[MODELS[-1]] - known[m]).mean())
                                                    if len(known) else None for m in MODELS[:-1]}))
    return result


def run_all(protocol):
    spec = read(protocol)
    score_receipt = read(spec['rolling_scores'])
    committed(spec['rolling_scores'])
    assert sha(score_receipt['scores']) == score_receipt['scores_sha256']
    scores = pd.read_parquet(ROOT / score_receipt['scores'])
    source = read(spec['v94_protocol'])
    sessions = pd.read_csv(ROOT / source['calendar'], parse_dates=['date']).date
    sessions = pd.DatetimeIndex(sessions[sessions.between(source['start'], source['end'])])
    assert sessions.is_unique and sessions.is_monotonic_increasing and len(sessions[::5]) == 670
    anchor_scores = {d: group for d, group in scores[scores.date.isin(sessions[::5])].groupby('date')}
    assert len(anchor_scores) == 670
    catalog = pd.read_csv(ROOT / spec['catalog'])
    factors = pd.read_csv(ROOT / source['factor_observations'])
    events = read(source['added_events']) + engine.audited_events()
    cash = read(source['cash_events']) + [cash_event(read(source['new_cash_review']))]
    cash.extend(event for event in events if not event.get('literal_mixed_coefficients'))
    mixed = [event for event in events if event.get('literal_mixed_coefficients')]
    evidence = pd.read_csv(ROOT / spec['suspension_evidence']).fillna('')
    evidence = evidence[evidence.leg.eq('exit') & evidence.exit_evidence_origin.isin(['PRIMARY', 'SUPPLEMENT'])
                        & evidence.exit_scope.eq('AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')]
    suspension = {key: group.to_dict('records') for key, group in evidence.groupby(['signal_date', 'symbol'])}
    buy_facts, sell_facts = read(spec['buy_facts']), read(spec['sell_facts'])
    interval = read(spec['interval_audit'])['fact']
    pauses = read(spec['pause_bindings'])['facts']
    frames = BoundedFrames()
    rows = []
    raw, report = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    raw.mkdir(parents=True)
    report.mkdir(parents=True)
    cases = raw / 'cases.jsonl.gz'
    with cases.open('xb') as binary, gzip.GzipFile(fileobj=binary, mode='wb', mtime=0) as stream:
        for i in range(0, len(sessions), 5):
            anchor = sessions[i]
            date = anchor.date().isoformat()
            picks = anchor_scores[anchor]
            symbols = set().union(*(set(picks.sort_values([m, 'symbol'], ascending=[False, True]).head(20).symbol)
                                    for m in MODELS))
            selected_cash = [e for e in cash if e['symbol'] in symbols and e['record_date'] >= date]
            selected_mixed = [e for e in mixed if e['symbol'] in symbols and e['record_date'] >= date]
            observations = factors[factors.symbol.isin(symbols) & factors.observed_date.ge(date)].to_dict('records')
            selected_catalog = catalog[catalog.symbol.isin(symbols)]
            for bps in COSTS:
                for model in MODELS:
                    if i + 6 >= len(sessions):
                        result = dict(signal_date=date, model=model, slippage_bps=bps, net_return=None,
                                      state='IMMATURE_H5_AT_FROZEN_END')
                        detail, proofs = None, None
                    else:
                        _, detail = engine.execute(sessions[i:], picks, model, bps, frames, selected_catalog,
                                                    selected_cash, selected_mixed, observations, suspension)
                        result, proofs = engine.classify(detail, buy_facts, sell_facts, interval, pauses, sessions)
                    rows.append(result)
                    stream.write((json.dumps(dict(result=result, ledger=detail, proofs=proofs),
                                              ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n').encode())
            if i % 250 == 0:
                print(f'{date}  {len(rows)} cases', flush=True)
    assert len(rows) == 670 * len(COSTS) * len(MODELS)
    counts = Counter('immature' if r['state'] == 'IMMATURE_H5_AT_FROZEN_END' else
                     'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in rows)
    stored_file = report / 'case_results.json'
    write(stored_file, rows)
    output = dict(status='HISTORICAL_FOUR_MODEL_COST_AND_SETTLEMENT_DIAGNOSTIC', checked_at=utcnow(),
                  protocol_sha256=sha(protocol), principal=200000, max_fraction=1, top_k=20, hold_sessions=5,
                  first_day=sessions[0].date().isoformat(), last_day=sessions[-1].date().isoformat(),
                  sample_counts=dict(counts), overall=comparison(rows), known_subsets_only=True,
                  by_year={str(y): comparison([r for r in rows if r['signal_date'].startswith(str(y))])
                           for y in sorted({d.year for d in sessions})},
                  output_sha256={str(p.relative_to(ROOT)): sha(p) for p in (cases, stored_file)},
                  untouched_holdout=False, continuous_account=False, qualified_win_rate=None, model_promoted=False)
    write(report / 'summary.json', output)
    print(json.dumps(dict(counts=counts, overall=output['overall']), ensure_ascii=False))


if __name__ == '__main__':
    protocol = sys.argv[1]
    committed(protocol)
    for file, digest in read(protocol)['frozen_sha256'].items():
        if sha(file) != digest:
            raise ValueError('Changed frozen input: ' + file)
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(huatai, 'HuataiReplay', StockDividendExitReplay),
          patch.object(engine, 'run', run_all)):
        stock.replay(protocol)
