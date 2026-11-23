"""Report historical positive-net frequencies with explicit unresolved outcomes."""
from itertools import combinations
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def calculate(protocol):
    committed(protocol)
    spec = read(protocol)
    reports = ROOT / spec['report_directory']
    audit = read(reports / 'verification.json')
    assert audit['status'] == 'PASS_FOUR_RANKINGS_AND_NET_ACCOUNTING'
    assert sha(reports / 'summary.json') == audit['source_summary_sha256']
    source = read(reports / 'summary.json')
    assert sha(protocol) == source['protocol_sha256']
    for file, digest in source['output_sha256'].items():
        assert sha(file) == digest
    cases = pd.DataFrame(read(reports / 'case_results.json'))
    inactive = cases.state.eq('IMMATURE_H5_AT_FROZEN_END')
    assert len(cases) == 8040 and inactive.sum() == 12
    mature = cases.loc[~inactive]
    output = []
    for bps in sorted(mature.slippage_bps.unique()):
        returns = mature[mature.slippage_bps.eq(bps)].pivot(index='signal_date', columns='model', values='net_return')
        assert len(returns) == 669 and set(returns) == set(MODELS)
        known = returns.notna()
        low = returns.gt(0).astype(int)
        high = (returns.gt(0) | ~known).astype(int)
        n = len(returns)
        win = {m: [float(low[m].sum() / n), float(high[m].sum() / n)] for m in MODELS}
        differences = {}
        for left, right in combinations(MODELS, 2):
            lower, upper = (low[left] - high[right]).sum(), (high[left] - low[right]).sum()
            differences[left + '_minus_' + right] = dict(
                possible_win_frequency_difference=[float(lower / n), float(upper / n)],
                direction_identified=bool(lower > 0 or upper < 0),
                jointly_settled=int((known[left] & known[right]).sum()))
        output.append(dict(slippage_bps=int(bps), mature_cohorts=n, by_model=win, pairs=differences))
    target = reports / 'missing_outcome_bounds.json'
    write(target, dict(status='HISTORICAL_MISSING_OUTCOME_COMPLETION_BOUNDS', checked_at=utcnow(),
                       case_file_sha256=sha(reports / 'case_results.json'), costs=output,
                       qualified_win_rate=None, predictive_interval=False))
    print(target)


if __name__ == '__main__':
    calculate(sys.argv[1])
