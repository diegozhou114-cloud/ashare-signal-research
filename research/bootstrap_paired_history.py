"""Estimate conditional paired uncertainty without removing missing dates from the clock."""
import sys

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def historical_panel(spec, audit):
    outcomes = {}
    for horizon, file in spec['case_files'].items():
        cases = pd.DataFrame(read(file)).set_index(['signal_date','model','slippage_bps'])
        assert cases.index.is_unique and len(cases) == 8040
        for row in audit['holdings'][horizon]['changes']:
            key = row['signal_date'], row['model'], row['slippage_bps']
            assert pd.isna(cases.at[key, 'net_return'])
            cases.at[key, 'net_return'] = row['net_return']
        raw = cases.net_return.xs(10, level='slippage_bps').unstack('model')
        assert len(raw) == 670 and raw.iloc[-1].isna().all()
        outcomes[horizon] = raw.iloc[:-1]
    full = pd.concat(outcomes, axis=1)
    matches = full.notna().all(axis=1)
    assert full.index[matches].tolist() == audit['common_dates']
    paired = {}
    for horizon, frame in outcomes.items():
        subset = frame.loc[matches]
        published = audit['common_10bp_metrics'][horizon]
        for model in subset:
            assert abs(subset[model].mean()-published['mean_net_return'][model]) < 1e-12
            assert subset[model].gt(0).mean() == published['positive_frequency'][model]
        baseline, candidate = subset['asr'], subset['asr_no_upfrac_v85']
        paired[horizon, 'mean_net_return'] = candidate-baseline
        paired[horizon, 'positive_frequency'] = candidate.gt(0).astype(int)-baseline.gt(0).astype(int)
    return pd.DataFrame(paired).reindex(full.index)


def intervals(panel, observations, block, draws, seed):
    size = len(panel)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, size, size=(draws,(size+block-1)//block))
    indices = ((starts[..., None] + np.arange(block)) % size).reshape(draws,-1)[:, :size]
    values = panel.to_numpy()
    counts = observations.to_numpy()[indices].sum(axis=1)
    assert (counts > 0).all()
    estimators = np.nansum(values[indices], axis=1) / counts[:, None]
    marginal = np.quantile(estimators, [.025,.975], axis=0).T
    tail = .025 / panel.shape[1]
    simultaneous = np.quantile(estimators, [tail,1-tail], axis=0).T
    return marginal, simultaneous, np.quantile(counts, [.025,.975]).tolist()


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    audit = read(spec['audit'])
    assert audit['status'] == 'PASS_FOUR_MODEL_ARCHIVED_HALT_RECONCILIATION'
    panel = historical_panel(spec, audit)
    observed = panel.notna().all(axis=1)
    assert len(panel) == 669 and int(observed.sum()) == len(audit['common_dates'])
    estimates = {}
    for block in spec['block_lengths']:
        marginal, simultaneous, sample_counts = intervals(panel, observed, block, spec['draws'], spec['seed'])
        estimates[str(block)] = dict(
            paired_cases_percentiles=sample_counts,
            horizons={
                h:{name:dict(point=float(panel[h,name].mean()), percentile_95=marginal[i].tolist(),
                             familywise_95=simultaneous[i].tolist())
                   for i,(horizon,name) in enumerate(panel.columns) if horizon == h}
                for h in spec['case_files']})
    target = ROOT / spec['report']
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(status='CONDITIONAL_HISTORICAL_PAIRED_BLOCK_BOOTSTRAP', checked_at=utcnow(),
        protocol_sha256=sha(protocol), scheduled_mature_dates=len(panel), joint_settled_dates=int(observed.sum()),
        draws=spec['draws'], block_lengths=spec['block_lengths'], single_side_slippage_bps=10,
        candidate_minus_asr=estimates, missing_outcome_bounds=audit['candidate_minus_asr_positive_frequency_bounds'],
        independently_observed_forward_cohorts=False, qualified_win_rate=None))
    print(target, len(panel), int(observed.sum()), flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
