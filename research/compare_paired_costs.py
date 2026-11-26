"""Compare the frozen models on dates settled at every registered cost."""
import argparse

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_net_cohorts_v94 import COSTS
from asr_signal_audit_v87 import committed
from bootstrap_paired_history import historical_panel, intervals
from run_cash_conservation_v139 import ROOT, read, sha, write


def compare(protocol, output):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    audit = read(spec['audit'])
    assert audit['status'] == 'PASS_FOUR_MODEL_ARCHIVED_HALT_RECONCILIATION'
    primary_panel = historical_panel(spec, audit)
    expected = pd.MultiIndex.from_product([COSTS, MODELS], names=['slippage_bps', 'model'])
    outcomes = {}
    for horizon, file in spec['case_files'].items():
        cases = pd.DataFrame(read(file)).set_index(['signal_date', 'slippage_bps', 'model'])
        assert cases.index.is_unique and len(cases) == 8040
        for adjustment in audit['holdings'][horizon]['changes']:
            identity = (adjustment['signal_date'], adjustment['slippage_bps'], adjustment['model'])
            assert pd.isna(cases.at[identity, 'net_return'])
            cases.at[identity, 'net_return'] = adjustment['net_return']
        panel = cases.net_return.unstack(['slippage_bps', 'model'])
        assert set(panel.columns) == set(expected) and panel.iloc[-1].isna().all()
        outcomes[horizon] = panel.reindex(columns=expected).iloc[:-1]
        assert outcomes[horizon].index.equals(primary_panel.index)

    full = pd.concat(outcomes, axis=1)
    settled = full.notna().all(axis=1)
    assert set(full.index[settled]).issubset(audit['common_dates'])
    observations = full.loc[settled]
    results = {}
    for cost in COSTS:
        paired, metrics = {}, {}
        for horizon in outcomes:
            cohort = observations[horizon][cost]
            positive = cohort.gt(0)
            metrics[horizon] = dict(mean_net_return=cohort.mean().to_dict(),
                                    positive_frequency=positive.mean().to_dict())
            candidate, baseline = 'asr_no_upfrac_v85', 'asr'
            paired[horizon, 'mean_net_return'] = cohort[candidate] - cohort[baseline]
            paired[horizon, 'positive_frequency'] = (
                positive[candidate].astype(int) - positive[baseline].astype(int))
        differences = pd.DataFrame(paired).reindex(full.index)
        if cost == 10:
            pd.testing.assert_frame_equal(differences.loc[settled], primary_panel.loc[settled])
        uncertainty = {}
        for block in spec['block_lengths']:
            _, simultaneous, _ = intervals(differences, settled, block, spec['draws'], spec['seed'])
            uncertainty[str(block)] = {
                h: {name: dict(point=float(differences[h, name].mean()), familywise_95=simultaneous[i].tolist())
                    for i, (key, name) in enumerate(differences.columns) if key == h}
                for h in outcomes}
        results[str(cost)] = dict(metrics=metrics, candidate_minus_asr=uncertainty)

    report = dict(status='CONDITIONAL_HISTORICAL_SAME_DATES_ACROSS_COSTS', checked_at=utcnow(),
                  protocol_sha256=sha(protocol), scheduled_mature_dates=len(full),
                  shared_dates=len(observations), shared_10bp_dates=len(audit['common_dates']),
                  primary_portfolio_cap=1, principal_cny=200000, draws=spec['draws'],
                  interval_family='Six paired metrics within each cost, across three horizons',
                  one_way_slippage_bps=results, qualified_win_rate=None)
    write(ROOT / output, report)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('output')
    arguments = cli.parse_args()
    compare(arguments.protocol, arguments.output)
