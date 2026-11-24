"""Compare cost and downside on one date population across all audited models."""
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def describe(values):
    losses = values[values.lt(0)]
    gains = values[values.gt(0)]
    return dict(mean_net_return=float(values.mean()), positive_frequency=float(values.gt(0).mean()),
                mean_worst_5pct=float(values.nsmallest((len(values) + 19) // 20).mean()),
                worst_net_return=float(values.min()), profit_factor=float(-gains.sum() / losses.sum()))


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    audit = read(spec['audit'])
    assert audit['status'] == 'PASS_FOUR_MODEL_ARCHIVED_HALT_RECONCILIATION'
    required_dates = audit['common_dates']
    costs = (5, 10, 20)
    matched = {}
    for horizon, case_file in spec['case_files'].items():
        cases = pd.DataFrame(read(case_file)).set_index(['signal_date', 'model', 'slippage_bps'])
        assert cases.index.is_unique and len(cases) == 8040
        for change in audit['holdings'][horizon]['changes']:
            key = (change['signal_date'], change['model'], change['slippage_bps'])
            assert pd.isna(cases.loc[key, 'net_return'])
            cases.loc[key, 'net_return'] = change['net_return']
        wide = cases.net_return.unstack(['slippage_bps', 'model'])
        assert set(wide.columns) == {(bps, model) for bps in costs for model in MODELS}
        matched[horizon] = wide.reindex(required_dates)
        assert matched[horizon].notna().all().all()
        for model in MODELS:
            values = matched[horizon][10][model]
            authority = audit['common_10bp_metrics'][horizon]
            assert abs(values.mean() - authority['mean_net_return'][model]) < 1e-12
            assert values.gt(0).mean() == authority['positive_frequency'][model]
    metrics = {h:{str(cost):{model:describe(frame[cost][model]) for model in MODELS} for cost in costs}
               for h, frame in matched.items()}
    holding = matched['5'][10]
    difference = holding.asr_no_upfrac_v85 - holding.asr
    sign_wins = holding.asr_no_upfrac_v85.gt(0).astype(int) - holding.asr.gt(0).astype(int)
    annual = {}
    for year, group in difference.groupby(difference.index.str[:4]):
        annual[year] = dict(observations=len(group), candidate_minus_asr=float(group.mean()),
                            positive_frequency_difference=float(sign_wins.loc[group.index].mean()))
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, dict(status='DESCRIPTIVE_MATCHED_ACCOUNT_COST_AND_DOWNSIDE_COMPARISON',
          protocol_sha256=sha(protocol), generated_at=utcnow(), dated_cohorts=len(required_dates),
          metrics=metrics, five_day_10bp_years=annual, paired_return_difference=dict(
              mean=float(difference.mean()), median=float(difference.median()),
              candidate_higher=int(difference.gt(0).sum()), equal=int(difference.eq(0).sum()),
              original_higher=int(difference.lt(0).sum())),
          sample_selection='Dates with all four audited 10 bp outcomes at all three horizons, matched at each cost',
          qualified_win_rate=None))
    print(output, len(required_dates))


if __name__ == '__main__':
    run(sys.argv[1])
