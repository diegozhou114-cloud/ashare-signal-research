"""Cross-check frozen ranking eligibility against dated Shenzhen name records."""
from collections import Counter
from pathlib import Path
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    scoring = read(spec['scoring'])
    assert sha(scoring['scores']) == scoring['scores_sha256']
    signals = pd.read_parquet(ROOT / scoring['scores'])
    assert not signals.duplicated(['date', 'symbol']).any()
    names = pd.read_csv(ROOT / spec['names'], parse_dates=['effective_date'])
    assert not names.duplicated(['symbol', 'effective_date']).any() and names.name_chain_issue.isna().all()
    shenzhen = signals[signals.symbol.str.startswith('sz')].sort_values(['date', 'symbol'])
    joined = pd.merge_asof(shenzhen, names.sort_values(['effective_date', 'symbol']),
                           by='symbol', left_on='date', right_on='effective_date')
    classifications = joined.after_name_state.fillna('UNKNOWN').value_counts().to_dict()
    alerts = joined.loc[joined.after_name_state.isin(['exit_name', 'risk_warning_name']),
                        ['date', 'symbol', 'after_name', 'effective_date', 'after_name_state']]
    rankings, unique_controls = {}, set()
    for model in MODELS:
        ranked = signals.sort_values(['date', model, 'symbol'], ascending=[True, False, True])
        top = ranked.groupby('date', sort=False).head(20).copy()
        top['rank'] = top.groupby('date', sort=False).cumcount() + 1
        changes = top[['date', 'symbol', 'rank']].merge(alerts, on=['date', 'symbol'], validate='one_to_one')
        rows = changes.to_dict('records')
        for row in rows:
            for date_key in ('date', 'effective_date'):
                row[date_key] = row[date_key].date().isoformat()
            unique_controls.add((row['date'], row['symbol']))
        rankings[model] = rows

    root = ROOT / spec['market_archive']
    inventory = read(root / 'manifest.json')
    bar_files = {row['symbol']:row['bars'] for row in inventory['results'] if row['ok']}
    broker_states = Counter()
    for symbol, dates in signals.groupby('symbol', sort=False):
        file = root / bar_files[symbol]['file']
        assert sha(file) == bar_files[symbol]['sha256']
        frame = pd.read_parquet(file, columns=['date', 'is_st', 'is_suspended', 'candidate_interval',
                                              'pit_eligible', 'source_row_valid']).set_index('date')
        selected = frame.reindex(dates.date)
        for column in selected:
            for value, count in selected[column].value_counts(dropna=False).items():
                broker_states[column, 'unknown' if pd.isna(value) else str(value).lower()] += int(count)
    states = {}
    for (column, flag), count in broker_states.items():
        states.setdefault(column, {})[flag] = count
    assert all(sum(counts.values()) == len(signals) for counts in states.values())
    target = ROOT / Path(spec['report'])
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(status='AUDITED_DATED_NAME_EVIDENCE_ON_FROZEN_RANKINGS', checked_at=utcnow(),
        protocol_sha256=sha(protocol), score_pairs=len(signals), symbols=signals.symbol.nunique(),
        vendor_archive_flags=states, shenzhen_pairs=len(shenzhen), shenzhen_name_evidence=classifications,
        warning_name_rows=len(alerts), warning_name_symbols=alerts.symbol.nunique(),
        warning_name_dates=alerts.date.nunique(), unique_top20_stock_dates=len(unique_controls),
        top20_by_model=rankings, publication_clock_verified=False,
        complete_historical_pool_verified=False, qualified_win_rate=None))
    print(target, len(alerts), {key:len(value) for key,value in rankings.items()})


if __name__ == '__main__':
    run(sys.argv[1])
