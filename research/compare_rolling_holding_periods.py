"""Compare fixed rankings at H1/H3, with H5 as a quote-reconstruction control."""
from collections import Counter
import sys

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from asr_upfrac_rolling import comparison
from run_cash_conservation_v139 import ROOT, read, sha, write

HORIZONS = (1, 3, 5)


def open_quotes(bars):
    if not bars.date.is_unique or not bars.date.is_monotonic_increasing:
        raise ValueError('Historical dates must be unique and sorted')
    def flag(column, value):
        return bars[column].eq(value).fillna(False) if column in bars else False

    blocked = (bars.volume.le(0) | flag('source_row_valid', False) | flag('is_suspended', True)
               | flag('is_st', True) | flag('limit_locked', True))
    prices = bars[['open', 'raw_open']].to_numpy(dtype=float)
    clean = ~blocked & np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)
    return bars.loc[clean].set_index('date').open


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for name, digest in spec['frozen_sha256'].items():
        assert sha(name) == digest, name
    score_receipt = read(spec['scores'])
    assert sha(score_receipt['scores']) == score_receipt['scores_sha256']
    historical = read(spec['historical'])
    scores = pd.read_parquet(ROOT / score_receipt['scores'])
    schedule = pd.read_csv(ROOT / historical['benchmark'], usecols=['date'], parse_dates=['date']).date
    days = pd.DatetimeIndex(schedule[schedule.between(historical['evaluation_start'], historical['cutoff'])])
    assert len(days) == 3350
    signal_days = days[::5]
    chosen = {d: {m: frame.sort_values([m, 'symbol'], ascending=[False, True]).symbol.head(20).tolist()
                  for m in MODELS} for d, frame in scores[scores.date.isin(signal_days)].groupby('date')}
    assert set(chosen) == set(signal_days)
    archive = read(historical['bars_manifest'])['results']
    indexed = {r['symbol']: r['bars'] for r in archive if r['ok']}
    quote_frames = {}
    for symbol in sorted({s for day in chosen.values() for selection in day.values() for s in selection}):
        info = indexed[symbol]
        path = ROOT / historical['feature_root'] / info['file']
        assert sha(path) == info['sha256']
        quote_frames[symbol] = open_quotes(pd.read_parquet(path))
    out = {}
    for horizon in HORIZONS:
        rows = []
        for i in range(0, len(days), 5):
            day = days[i]
            row = dict(date=day.date().isoformat(), status='UNMATURED')
            rows.append(row)
            if i + 1 + horizon >= len(days):
                continue
            entry, exit = days[i + 1], days[i + 1 + horizon]
            symbols = set().union(*map(set, chosen[day].values()))
            targets = {}
            for symbol in symbols:
                opens = quote_frames[symbol]
                if entry in opens and exit in opens:
                    targets[symbol] = opens.loc[exit] / opens.loc[entry] - 1
            row['status'] = 'MISSING_TOP20_QUOTES'
            row['top20_observed'] = {m: sum(s in targets for s in chosen[day][m]) for m in MODELS}
            if min(row['top20_observed'].values()) < 20:
                continue
            by_model = {m: np.asarray([targets[s] for s in chosen[day][m]]) for m in MODELS}
            row.update(status='COMPLETE_FOUR_MODEL_TOP20_QUOTES',
                       means={m: float(r.mean()) for m, r in by_model.items()},
                       positive={m: float((r > 0).mean()) for m, r in by_model.items()})
        if horizon == 5:
            previous = read(spec['h5_control'])['cohorts']
            assert rows == previous
        out[str(horizon)] = dict(comparison(rows),
            status_by_year={str(year): dict(Counter(r['status'] for r in rows if r['date'].startswith(str(year))))
                            for year in sorted({d.year for d in days})}, cohorts=rows)
    report = ROOT / spec['output']
    write(report, dict(status='HISTORICAL_FIXED_RANKING_QUOTE_HORIZON_SENSITIVITY', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), h5_control_exact=True, horizon_results=out,
                       exact_trading_session_prices=True, net_settlement=False, qualified_win_rate=None))
    print({h: {k: r[k] for k in ('statuses', 'ablation_minus_baseline_mean_quote_return')} for h, r in out.items()})


if __name__ == '__main__':
    run(sys.argv[1])
