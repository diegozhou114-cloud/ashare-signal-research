"""Count simultaneous positions in consecutive independent historical windows."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_net_cohorts_v94 import COSTS
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def audit(protocol, output):
    committed(protocol)
    spec = read(protocol)
    results = {}
    for horizon, contract in spec['replays'].items():
        assert sha(contract) == spec['frozen_sha256'][contract]
        config = read(contract)
        public = Path(config['report_directory'])
        summary_path = public / 'summary.json'
        verification_path = public / 'verification.json'
        for file in (summary_path, verification_path):
            assert sha(file) == spec['frozen_sha256'][str(file)]
        assert read(verification_path)['source_summary_sha256'] == sha(summary_path)
        summary = read(summary_path)
        ledger = Path(config['data_directory']) / 'cases.jsonl.gz'
        assert summary['output_sha256'][str(ledger)] == sha(ledger)
        calendar = read(config['v94_protocol'])
        assert sha(calendar['calendar']) == config['frozen_sha256'][calendar['calendar']]
        date = pd.read_csv(ROOT/calendar['calendar'], usecols=['date']).date
        dates = date[date.between(calendar['start'], calendar['end'])].tolist()
        anchors = {day: index for index, day in enumerate(dates[::5])}
        indices = {day: index for index, day in enumerate(dates)}
        counts = {(model, cost): Counter() for model in MODELS for cost in COSTS}
        previous = {}
        with gzip.open(ROOT/ledger, 'rt') as stream:
            for row in map(json.loads, stream):
                result, detail = row['result'], row['ledger']
                signal = result['signal_date']
                key = result['model'], result['slippage_bps']
                prior = previous.get(key)
                previous[key] = result, detail
                if detail is None or prior is None:
                    continue
                old_result, old = prior
                assert anchors[signal] == anchors[old_result['signal_date']] + 1
                entry = dates[indices[signal] + 1]
                buys = [order for order in detail['orders'] if order['side'] == 'buy' and order['filled_qty']]
                assert all(order['date'] == entry for order in buys)
                count = counts[key]
                if not buys:
                    count['next_window_without_simulated_purchase'] += 1
                elif old_result['end_date'] < entry and old_result['net_return'] is not None:
                    count['previous_window_already_settled'] += 1
                else:
                    snapshots = [row for row in old['equity']
                                 if row['date'] == entry and row['state'] == 'KNOWN_DIAGNOSTIC']
                    if not snapshots:
                        count['missing_prior_position_on_entry_day'] += 1
                        continue
                    position, = snapshots
                    if any(position['physical_shares'].values()):
                        count['prior_shares_remaining_with_next_window_purchase'] += 1
                    else:
                        count['previous_window_no_remaining_shares'] += 1
        assert all(sum(value.values()) == len(anchors) - 2 for value in counts.values())
        results[horizon] = {str(cost): {model: dict(counts[model, cost]) for model in MODELS} for cost in COSTS}

    report = dict(status='HISTORICAL_INDEPENDENT_WINDOW_OVERLAP_DIAGNOSTIC', checked_at=utcnow(),
                  protocol_sha256=sha(protocol), principal_per_window_cny=200000,
                  measurement='The next independent window simulated an opening purchase while the previous window had shares remaining at that day’s close.',
                  continuous_account_return=None, horizons=results)
    write(ROOT/output, report)
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('output')
    args = cli.parse_args()
    audit(args.protocol, args.output)
