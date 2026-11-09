"""Registered, read-only ASR diagnostics; never trains or enables trading.

The two rule concepts are adapted from shy3130/tick-stock-panel at
b8303417f18124aa541e39949affee41968ad468 (MIT; research/licenses/tsp-MIT.txt).
ASR indicators, simple rankers and the fixed five-session exit are explicit
adaptations, not a reproduction of TSP's indicators, scoring or performance.
"""
import numpy as np
import pandas as pd

from asr_replay_v8 import feature_rows, top_predictions

NAMES = ('asr', 'ridge', 'tsp_reversal_adapted', 'tsp_volume_adapted')
SCORE_ATOL = float(np.finfo(np.float32).eps)  # Existing v8 audit's float32 precision contract.


def risk_mask(symbol, dates, cases):
    """Date-only notices are usable strictly after publication, never backwards."""
    days = pd.Series(pd.to_datetime(dates)).reset_index(drop=True)
    blocked = pd.Series(False, index=days.index)
    for case in cases:
        published = case.get('delisting_period_published_date')
        if case['symbol'] == symbol and published and case.get('delisting_period_start'):
            blocked |= days.gt(pd.Timestamp(published))
    return blocked.to_numpy()


def entry_overlay(bars, symbol, cases):
    """Only disqualify buys. Missing PIT evidence stays missing; sells still run."""
    result = bars.copy()
    if 'pit_eligible' not in result:
        result['pit_eligible'] = None
    result.loc[risk_mask(symbol, result.date, cases), 'pit_eligible'] = False
    return result


def decision_features(bars, symbol, sessions, spec, cases):
    """Use exactly the frozen causal66 and technical qualification path.

    feature_rows also computes diagnostic labels. Drop them immediately; they
    never reach scoring, qualification, ranking or the causality comparison.
    """
    x, columns = feature_rows(bars, symbol, sessions, spec)
    x = x.drop(columns='forward_ret')
    b = bars[bars.candidate_interval].reset_index(drop=True)
    volume = b.volume_shares if 'volume_shares' in b else b.volume
    ratio = volume / volume.shift(1).rolling(5).mean().replace(0, np.nan)
    previous_ma20 = (b.close / b.close.rolling(20).mean() - 1).astype('float32').shift(1)
    x['volume_ratio_previous5'] = x.date.map(pd.Series(ratio.to_numpy(), index=b.date))
    prev = x.date.map(pd.Series(previous_ma20.to_numpy(), index=b.date))
    bullish = x.date.map(pd.Series(b.close.gt(b.open).to_numpy(), index=b.date))
    x['rule_reversal'] = x.rsi14.lt(.30) & x.ret_1.gt(.01) & x.ma_5.gt(0)
    x['rule_volume'] = (x.ma_20.gt(0) & prev.le(0) &
                        x.volume_ratio_previous5.ge(2) & bullish.eq(True))
    x['risk_blocked'] = risk_mask(symbol, x.date, cases)
    return x, columns


def score_decisions(panel, columns, folds, apply_risk=True):
    """All four strategies use the same historical pool, clock and risk rule."""
    eligible = panel.loc[~panel.risk_blocked] if apply_risk else panel
    parts = []
    for start, end, models in folds:
        day = eligible[eligible.date.ge(start) & eligible.date.lt(end)]
        if day.empty:
            continue
        result = day[['date', 'symbol']].copy()
        for name in ('asr', 'ridge'):
            result[name] = models[name].predict(day[columns])
            if not np.isfinite(result[name]).all():
                raise ValueError('Nonfinite model score: ' + name)
        result['tsp_reversal_adapted'] = day.ret_1.where(day.rule_reversal)
        result['tsp_volume_adapted'] = day.volume_ratio_previous5.where(day.rule_volume)
        parts.append(result)
    if not parts:
        return pd.DataFrame(columns=['date', 'symbol', *NAMES])
    result = pd.concat(parts, ignore_index=True).sort_values(['date', 'symbol']).reset_index(drop=True)
    if result.duplicated(['date', 'symbol']).any():
        raise ValueError('Overlapping model folds')
    return result


def perturb_future(bars, cutoff):
    """Change prices, quantities and status together; leave every past row intact."""
    b = bars.copy()
    mask = b.date.gt(pd.Timestamp(cutoff))
    scale = pd.Series(1.1 + np.arange(len(b)) % 11 / 100, index=b.index)
    for col in ('open', 'high', 'low', 'close', 'raw_open', 'raw_high', 'raw_low', 'raw_close'):
        if col in b:
            b.loc[mask, col] = b.loc[mask, col] * scale[mask]
    for col in ('volume', 'volume_shares', 'amount'):
        if col in b:
            b[col] = b[col].astype(float)
            b.loc[mask, col] = b.loc[mask, col] * scale[mask] * 1.7
    # Keep future identity rows present so altered future prices really reach
    # feature computation; otherwise this would just repeat the truncation test.
    for col in ('is_st', 'is_suspended', 'source_row_valid'):
        b.loc[mask, col] = ~b.loc[mask, col].eq(True)
    if 'pit_eligible' in b:
        b.loc[mask, 'pit_eligible'] = True
    return b


def assert_decision_invariance(baseline, variant, scores, new_scores, cutoff, sessions):
    """Compare full past candidate membership/features/scores and all past Top20s."""
    def before(frame):
        return frame[frame.date.le(pd.Timestamp(cutoff))].sort_values(['date', 'symbol']).reset_index(drop=True)
    left, right = before(baseline), before(variant)
    if left.empty:
        raise ValueError('No past decisions to audit')
    pd.testing.assert_frame_equal(left, right, check_exact=True)
    a, b = before(scores), before(new_scores)
    pd.testing.assert_frame_equal(a[['date', 'symbol']], b[['date', 'symbol']], check_exact=True)
    errors = {}
    for name in NAMES:
        av, bv = a[name].to_numpy(dtype=float), b[name].to_numpy(dtype=float)
        tolerance = SCORE_ATOL if name == 'ridge' else 0.
        if not np.allclose(av, bv, rtol=0, atol=tolerance, equal_nan=True):
            raise AssertionError('Past score changed: ' + name)
        finite = np.isfinite(av) & np.isfinite(bv)
        errors[name] = float(np.max(np.abs(av[finite] - bv[finite]))) if finite.any() else 0.
        ta, tb = top_predictions(a, name, sessions), top_predictions(b, name, sessions)
        pd.testing.assert_frame_equal(ta[['date', 'symbol']], tb[['date', 'symbol']], check_exact=True)
    return dict(status='PASS', decision_rows=len(left), score_rows=len(a),
                decision_values=int(left.size), max_abs_score_error=errors,
                all_past_top20_members_and_order_equal=True)


def genuine_settlement_gate():
    """Observed provider data and partial fixtures cannot authorize physical replay."""
    from settlement_bridge_v9 import require_model_qualification
    evidence = dict(complete_event_coverage=False, strict_pit=False,
                    exit_risk_coverage=False, all_action_types_supported=False,
                    historical_fees_verified=False)
    try:
        require_model_qualification(evidence)
    except ValueError as error:
        return dict(status='BLOCKED', missing=[k for k, v in evidence.items() if not v],
                    reason=str(error), qualified_win_rate=None,
                    live_trading_approved=False, full_physical_replay_started=False)
    raise AssertionError('Incomplete evidence unexpectedly qualified')
