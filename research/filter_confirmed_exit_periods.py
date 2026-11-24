"""Apply only pre-effective public delisting notices to the frozen scoring panel."""
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def top20(panel, model):
    return panel.sort_values(['date', model, 'symbol'], ascending=[True, False, True]).groupby('date').head(20)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    scoring, verified = read(spec['scoring']), read(spec['notices'])
    assert sha(scoring['scores']) == scoring['scores_sha256']
    assert verified['status'] == 'AUDITED_RETIREMENT_PERIOD_NOTICE_DATES'
    scores = pd.read_parquet(ROOT / scoring['scores'])
    names = pd.read_csv(ROOT / spec['name_events'], parse_dates=['effective_date'])
    assert not names.duplicated(['symbol','effective_date']).any()
    dates = scores[scores.symbol.str.startswith('sz')][['date','symbol']].sort_values(['date','symbol'])
    joined = pd.merge_asof(dates, names.sort_values(['effective_date','symbol']),
                           by='symbol', left_on='date', right_on='effective_date')
    exit_rows = joined.loc[joined.after_name_state.eq('exit_name')].copy()
    facts = pd.DataFrame(verified['accepted'])
    facts['effective_date'] = pd.to_datetime(facts['effective_date'])
    removed = exit_rows.merge(facts[['symbol','effective_date','published_date','url']],
                              on=['symbol','effective_date'], how='left', validate='many_to_one')
    assert removed.published_date.notna().all()
    assert pd.to_datetime(removed.published_date).lt(removed.effective_date).all()
    excluded = pd.MultiIndex.from_frame(removed[['date','symbol']])
    membership = pd.MultiIndex.from_frame(scores[['date','symbol']])
    filter_mask = membership.isin(excluded)
    assert int(filter_mask.sum()) == len(removed)
    retained = scores.loc[~filter_mask].reset_index(drop=True)
    scope = {}
    for model in MODELS:
        before = top20(scores, model).groupby('date').symbol.apply(tuple)
        after = top20(retained, model).groupby('date').symbol.apply(tuple)
        assert before.index.equals(after.index)
        scope[model] = [date.date().isoformat() for date in before[before.ne(after)].index]
    target = ROOT / spec['filtered_scores']
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as stream:
        retained.to_parquet(stream, index=False)
    evidence = removed[['date','symbol','effective_date','published_date','url']].copy()
    for name in ('date','effective_date'):
        evidence[name] = evidence[name].dt.strftime('%Y-%m-%d')
    write(ROOT / spec['report'], dict(status='FILTERED_AFFIRMATIVE_PRE_EFFECTIVE_EXIT_NOTICES', checked_at=utcnow(),
       protocol_sha256=sha(protocol), original_scores_sha256=scoring['scores_sha256'],
       scores=str(target.relative_to(ROOT)), scores_sha256=sha(target), source_rows=len(scores),
       filtered_rows=len(retained), filtered_symbol_dates=evidence.to_dict('records'), changed_top20_dates=scope,
       complete_historical_pool_verified=False, qualified_win_rate=None))
    print('Removed',len(removed),'rows. Affected model dates:',{key:len(value) for key,value in scope.items()})


if __name__ == '__main__':
    run(sys.argv[1])
