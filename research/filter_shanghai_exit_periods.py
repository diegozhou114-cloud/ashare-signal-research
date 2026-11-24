"""Extend the frozen eligibility correction with verified Shanghai intervals."""
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from filter_confirmed_exit_periods import top20
from run_cash_conservation_v139 import ROOT, read, sha, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    previous = read(spec['scoring'])
    proof = read(spec['notices'])
    assert proof['status'] == 'AUDITED_SHANGHAI_RETIREMENT_PERIOD_STARTS'
    assert sha(previous['scores']) == previous['scores_sha256']
    scores = pd.read_parquet(ROOT / previous['scores'])
    periods = pd.DataFrame([r for r in proof['assessments'] if r['state'] == 'VERIFIED_PERIOD'])
    assert periods.symbol.is_unique
    assert (periods.published_date.lt(periods.effective_date)
            & periods.effective_date.lt(periods.end_exclusive)).all()
    dates = scores[['date', 'symbol']].merge(
        periods[['symbol', 'effective_date', 'end_exclusive', 'published_date']], on='symbol',
        how='inner', validate='many_to_one')
    removed = dates[dates.date.ge(dates.effective_date) & dates.date.lt(dates.end_exclusive)].copy()
    keys = pd.MultiIndex.from_frame(removed[['date', 'symbol']])
    keep = ~pd.MultiIndex.from_frame(scores[['date', 'symbol']]).isin(keys)
    assert int((~keep).sum()) == len(removed)
    retained = scores.loc[keep].reset_index(drop=True)
    scope = {}
    for model in MODELS:
        before = top20(scores, model).groupby('date').symbol.apply(tuple)
        after = top20(retained, model).groupby('date').symbol.apply(tuple)
        assert before.index.equals(after.index)
        scope[model] = before[before.ne(after)].index.strftime('%Y-%m-%d').tolist()
    target = ROOT / spec['filtered_scores']
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        retained.to_parquet(stream, index=False)
    removed['date'] = removed['date'].dt.strftime('%Y-%m-%d')
    write(ROOT / spec['report'], dict(status='FILTERED_AFFIRMATIVE_PRE_EFFECTIVE_EXIT_NOTICES',
         checked_at=utcnow(), protocol_sha256=sha(protocol), original_scores_sha256=previous['scores_sha256'],
         scores=str(target.relative_to(ROOT)), scores_sha256=sha(target), source_rows=len(scores),
         filtered_rows=len(retained), shanghai_removed=removed.to_dict('records'),
         changed_top20_dates=scope, complete_historical_pool_verified=False, qualified_win_rate=None))
    print('Removed', len(removed), 'Shanghai rows. Changed dates:', {model:len(dates) for model, dates in scope.items()})


if __name__ == '__main__':
    run(sys.argv[1])
