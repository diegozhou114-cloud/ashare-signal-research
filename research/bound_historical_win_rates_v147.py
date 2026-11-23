"""Bound mature reset-sleeve win rates without assumptions about missing outcomes."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
from itertools import combinations
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def run(protocol):
    raw = (ROOT/protocol).read_bytes()
    if raw != subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered comparison')
    spec = json.loads(raw)
    if any(sha(p) != digest for p,digest in spec['frozen_sha256'].items()):
        raise ValueError('Changed comparison inputs')
    with gzip.open(ROOT/spec['classifications'],'rt') as stream:
        rows = pd.DataFrame(json.loads(line)['result'] for line in stream)
    identity = ['signal_date','model','slippage_bps']
    if len(rows) != 6030 or rows.duplicated(identity).any():
        raise ValueError('Changed historical case population')
    immature = rows.state.eq('IMMATURE_H5_AT_FROZEN_END')
    if immature.sum() != 9 or rows.loc[immature,'net_return'].notna().any():
        raise ValueError('Changed maturity condition')
    mature = rows.loc[~immature]
    models = spec['models']
    outcomes = []
    for cost in spec['costs_bps']:
        matrix = mature.loc[mature.slippage_bps.eq(cost)].pivot(index='signal_date',columns='model',values='net_return')
        if len(matrix) != 669 or set(matrix.columns) != set(models):
            raise ValueError('Changed common mature signal calendar')
        if not np.isfinite(matrix.stack().to_numpy()).all():
            raise ValueError('Nonfinite settled outcome')
        observed = matrix.notna()
        known_positive = matrix.gt(0)
        lower = known_positive.astype(int)
        upper = (known_positive | ~observed).astype(int)
        n = len(matrix)
        separate = {}
        for model in models:
            settled = int(observed[model].sum())
            wins = int(lower[model].sum())
            separate[model] = dict(settled=settled,unresolved=n-settled,positive_settled=wins,
                mature_win_rate_bounds=[wins/n,int(upper[model].sum())/n])
        pairs = []
        for a,b in combinations(models,2):
            same_observed = observed[a] & observed[b]
            min_delta = int((lower[a]-upper[b]).sum())
            max_delta = int((upper[a]-lower[b]).sum())
            assert min_delta <= max_delta
            pairs.append(dict(model=a,comparison=b,common_observed_dates=int(same_observed.sum()),
                fixed_winner_advantage_bounds=[min_delta,max_delta],mature_win_rate_difference_bounds=[min_delta/n,max_delta/n],
                sign_identified=min_delta>0 or max_delta<0))
        outcomes.append(dict(slippage_bps=cost,mature_signal_dates=n,models=separate,pairs=pairs))
    target = ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=True)
    report = dict(computed_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        source='independently audited historical reset sleeves for all three models',
        scope='historical finite-sample outcome-completion ranges; no sampling significance, imputation or continuous account',
        immature_cases_excluded=int(immature.sum()),cost_scenarios=outcomes,qualified_win_rate=None)
    with target.open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')
    print('Historical bounds:',target.relative_to(ROOT))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    run(parser.parse_args().protocol)
